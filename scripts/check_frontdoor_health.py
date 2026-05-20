#!/usr/bin/env python3
"""Front-door substrate health — threshold checks over sessions.db + raw_store.db.

Monitors the four front-door primitives (Profile Card, Topic Card, Response
Policy) that run on every voice turn. Each metric is independent; the script
prints a one-line status per metric and sets exit code:

    0 — all metrics OK
    1 — at least one WARN
    2 — at least one BREACH

Usage:
    uv run poe check-frontdoor-health
    uv run python scripts/check_frontdoor_health.py
"""

import sqlite3
import sys

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class Status(Enum):
    OK = "OK"
    WARN = "WARN"
    BREACH = "BREACH"


@dataclass(frozen=True)
class MetricResult:
    name: str
    status: Status
    value: float | None
    message: str


# Floors — kept module-level so tests can monkeypatch if needed.
PROFILE_REGEN_LAG_P95_SECONDS = 300.0  # 5 minutes
TOPIC_FRESHNESS_FLOOR_PCT = 80.0
TOPIC_VOCAB_CURRENCY_FLOOR_PCT = 70.0
POLICY_INTENT_DOMINANCE_CEILING_PCT = 60.0

# Below this row count, a metric returns OK with a "skipped — insufficient data"
# message rather than alerting on noise.
_MIN_SAMPLE = 5


# ── DB path helpers (test seam) ──────────────────────────────────────────────


def _sessions_db_path() -> Path:
    from core.config import settings

    return settings.paths.sessions_db


def _raw_store_db_path() -> Path:
    from core.config import settings

    return settings.paths.raw_store_db


# ── Metric 1: Profile Card regen lag ─────────────────────────────────────────


def metric_profile_regen_lag(conn: sqlite3.Connection) -> MetricResult:
    """p95 lag from a fact change to the next Profile Card regeneration.

    If a fact has changed but no profile_attrs row exists with
    generated_at >= changed_at, lag is "open" (counted from changed_at to
    now). p95 > 5min → breach.
    """
    rows = conn.execute(
        """
        SELECT
          (julianday(COALESCE(
              (SELECT MIN(generated_at) FROM profile_attrs p
                 WHERE p.generated_at >= h.changed_at),
              datetime('now')
          )) - julianday(h.changed_at)) * 86400.0 AS lag_seconds
        FROM facts_history h
        WHERE h.changed_at >= datetime('now', '-7 days')
        ORDER BY lag_seconds ASC
        """
    ).fetchall()
    name = "profile_regen_lag"
    if len(rows) < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {len(rows)} fact changes in last 7d",
        )
    lags = [float(r[0]) for r in rows]
    idx = max(0, min(len(lags) - 1, int(round(0.95 * (len(lags) - 1)))))
    p95 = lags[idx]
    threshold = PROFILE_REGEN_LAG_P95_SECONDS
    if p95 > threshold:
        return MetricResult(
            name, Status.BREACH, p95,
            f"p95 lag {p95:.0f}s exceeds {threshold:.0f}s "
            f"floor (n={len(lags)})",
        )
    return MetricResult(
        name, Status.OK, p95,
        f"p95 lag {p95:.0f}s within {threshold:.0f}s floor (n={len(lags)})",
    )


# ── Metric 2: Topic Card freshness ───────────────────────────────────────────


def metric_topic_freshness(conn: sqlite3.Connection) -> MetricResult:
    """Coverage: % of last-7d-accessed contents that have any topic_attrs row.

    Catches the "fetched but never extracted" regression.
    """
    row = conn.execute(
        """
        SELECT
          COUNT(*) AS total,
          SUM(CASE WHEN EXISTS (
              SELECT 1 FROM topic_attrs t WHERE t.content_id = c.content_id
          ) THEN 1 ELSE 0 END) AS covered
        FROM contents c
        WHERE c.last_accessed_at >= datetime('now', '-7 days')
        """
    ).fetchone()
    name = "topic_freshness"
    total = int(row[0] or 0)
    covered = int(row[1] or 0)
    if total < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {total} contents accessed in last 7d",
        )
    pct = 100.0 * covered / total
    floor = TOPIC_FRESHNESS_FLOOR_PCT
    if pct < floor:
        return MetricResult(
            name, Status.BREACH, pct,
            f"coverage {pct:.0f}% ({covered}/{total}) below {floor:.0f}% floor",
        )
    return MetricResult(
        name, Status.OK, pct,
        f"coverage {pct:.0f}% ({covered}/{total})",
    )


# ── Metric 3: Topic Card vocab currency ──────────────────────────────────────


def metric_topic_vocab_currency(conn: sqlite3.Connection) -> MetricResult:
    """Share of active topic_attrs (for last-7d-accessed content) belonging to
    the most-recent generator_version.

    "Most-recent" = the version with the latest MAX(generated_at). If its
    share among active rows is below 70%, old-version artefacts haven't been
    re-extracted — silent vocabulary drift.
    """
    rows = conn.execute(
        """
        SELECT t.generator_version, t.generated_at
        FROM topic_attrs t
        WHERE t.valid_to IS NULL
          AND EXISTS (
              SELECT 1 FROM contents c
              WHERE c.content_id = t.content_id
                AND c.last_accessed_at >= datetime('now', '-7 days')
          )
        """
    ).fetchall()
    name = "topic_vocab_currency"
    if len(rows) < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {len(rows)} active topic_attrs rows",
        )
    current_version = max(rows, key=lambda r: r[1])[0]
    current_count = sum(1 for r in rows if r[0] == current_version)
    pct = 100.0 * current_count / len(rows)
    floor = TOPIC_VOCAB_CURRENCY_FLOOR_PCT
    if pct < floor:
        return MetricResult(
            name, Status.BREACH, pct,
            f"current version {current_version!r} only {pct:.0f}% "
            f"({current_count}/{len(rows)}) — below {floor:.0f}% floor",
        )
    return MetricResult(
        name, Status.OK, pct,
        f"current version {current_version!r} = {pct:.0f}% "
        f"({current_count}/{len(rows)})",
    )


# ── Metric 4: Policy intent diversity ────────────────────────────────────────


def metric_policy_intent_diversity(conn: sqlite3.Connection) -> MetricResult:
    """Dominant intent share over the last 100 policy_log rows. >60% → breach.

    Catches intent-classifier collapse (the same failure mode as Bug #1, but
    on the policy side instead of the lens side).
    """
    rows = conn.execute(
        """
        SELECT intent, COUNT(*) AS c FROM (
          SELECT intent FROM policy_log ORDER BY id DESC LIMIT 100
        )
        GROUP BY intent
        ORDER BY c DESC
        """
    ).fetchall()
    name = "policy_intent_diversity"
    total = sum(int(r[1]) for r in rows)
    if total < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {total} policy_log rows",
        )
    top_intent, top_count = rows[0][0], int(rows[0][1])
    pct = 100.0 * top_count / total
    ceiling = POLICY_INTENT_DOMINANCE_CEILING_PCT
    if pct > ceiling:
        return MetricResult(
            name, Status.BREACH, pct,
            f"intent {top_intent!r} at {pct:.0f}% ({top_count}/{total}) "
            f"exceeds {ceiling:.0f}% ceiling",
        )
    return MetricResult(
        name, Status.OK, pct,
        f"top intent {top_intent!r} at {pct:.0f}% ({top_count}/{total})",
    )


# ── main ─────────────────────────────────────────────────────────────────────


def _format_line(r: MetricResult) -> str:
    return f"{r.status.value:6} {r.name:28} {r.message}"


def main() -> int:
    sessions_db = _sessions_db_path()
    raw_store_db = _raw_store_db_path()

    results: list[MetricResult] = []
    with sqlite3.connect(sessions_db) as sconn:
        results.append(metric_profile_regen_lag(sconn))
        results.append(metric_policy_intent_diversity(sconn))
    with sqlite3.connect(raw_store_db) as rconn:
        results.append(metric_topic_freshness(rconn))
        results.append(metric_topic_vocab_currency(rconn))

    # Stable, intuitive output order
    order = {
        "profile_regen_lag": 0,
        "topic_freshness": 1,
        "topic_vocab_currency": 2,
        "policy_intent_diversity": 3,
    }
    results.sort(key=lambda r: order[r.name])

    print("Front-door substrate health")
    print(f"  sessions.db:  {sessions_db}")
    print(f"  raw_store.db: {raw_store_db}")
    print()
    for r in results:
        print(_format_line(r))

    if any(r.status == Status.BREACH for r in results):
        return 2
    if any(r.status == Status.WARN for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
