#!/usr/bin/env python3
"""Front-door substrate health — threshold checks over sessions.db + raw_store.db.

Monitors the four front-door primitives (Profile Card, Topic Card, Response
Policy) that run on every voice turn. Each metric is independent; the script
prints a one-line status per metric and sets exit code:

    0 — all metrics OK
    1 — at least one WARN
    2 — at least one BREACH

Each metric is designed to detect a *silent* failure — one the user wouldn't
otherwise hear in voice-quality drop. Metrics that proxy something the voice
loop already surfaces (e.g. Profile Card regen lag, which the user notices
the instant the agent forgets a fact) deliberately are NOT here.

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


# Floors / ceilings — module-level so tests can monkeypatch if needed.
POLICY_LOG_SILENT_SESSION_CEILING_PCT = 10.0
TOPIC_FRESHNESS_FLOOR_PCT = 75.0
TOPIC_CARD_EMPTY_CEILING_PCT = 5.0
POLICY_INTENT_DOMINANCE_CEILING_PCT = 60.0

# Below this row count, a metric returns OK with a "skipped — insufficient data"
# message rather than alerting on noise.
_MIN_SAMPLE = 3

# Pipeline-era guard for topic_freshness — contents older than this are
# excluded from the denominator (the Topic Card pipeline shipped at v0.26.0,
# so older content legitimately won't have extractions).
_PIPELINE_ERA_DAYS = 90

# Topic-Card-value-length threshold for the empty-injection detector.
# Anything shorter is treated as semantically empty.
_MIN_TOPIC_VALUE_LEN = 10


# ── DB path helpers (test seam) ──────────────────────────────────────────────


def _sessions_db_path() -> Path:
    from core.config import settings

    return settings.paths.sessions_db


def _raw_store_db_path() -> Path:
    from core.config import settings

    return settings.paths.raw_store_db


# ── Metric 1: policy_log write silence ───────────────────────────────────────


def metric_policy_log_freshness(conn: sqlite3.Connection) -> MetricResult:
    """Of last-7d sessions, what share completed without any policy_log row?

    Catches the failure mode where the response-policy classifier (or its log
    write) silently stops firing — `policy_intent_diversity` would happily
    read a stale row window from prior weeks and report OK forever.
    """
    row = conn.execute(
        """
        WITH recent_sessions AS (
          SELECT session_id FROM sessions
          WHERE started_at >= datetime('now', '-7 days')
        )
        SELECT
          (SELECT COUNT(*) FROM recent_sessions) AS total,
          (SELECT COUNT(*) FROM recent_sessions s
            WHERE NOT EXISTS (
              SELECT 1 FROM policy_log p WHERE p.session_id = s.session_id
            )
          ) AS silent
        """
    ).fetchone()
    name = "policy_log_freshness"
    total = int(row[0] or 0)
    silent = int(row[1] or 0)
    if total < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {total} sessions in last 7d",
        )
    silent_pct = 100.0 * silent / total
    ceiling = POLICY_LOG_SILENT_SESSION_CEILING_PCT
    if silent_pct > ceiling:
        return MetricResult(
            name, Status.BREACH, silent_pct,
            f"{silent}/{total} sessions silent ({silent_pct:.0f}%) — "
            f"above {ceiling:.0f}% ceiling",
        )
    return MetricResult(
        name, Status.OK, silent_pct,
        f"{silent}/{total} sessions silent ({silent_pct:.0f}%)",
    )


# ── Metric 2: Topic Card freshness ───────────────────────────────────────────


def metric_topic_freshness(conn: sqlite3.Connection) -> MetricResult:
    """Coverage: % of last-7d-accessed contents (stored within pipeline era)
    that have at least one *active* topic_attrs row.

    Pipeline-era guard excludes pre-v0.26.0 contents that the user re-reads —
    they have no Topic Card not because extraction failed but because the
    pipeline didn't exist when they were stored. `valid_to IS NULL` ensures
    soft-deleted rows don't count as covered.
    """
    row = conn.execute(
        f"""
        SELECT
          COUNT(*) AS total,
          SUM(CASE WHEN EXISTS (
              SELECT 1 FROM topic_attrs t
              WHERE t.content_id = c.content_id
                AND t.valid_to IS NULL
          ) THEN 1 ELSE 0 END) AS covered
        FROM contents c
        WHERE c.last_accessed_at >= datetime('now', '-7 days')
          AND c.stored_at        >= datetime('now', '-{_PIPELINE_ERA_DAYS} days')
        """
    ).fetchone()
    name = "topic_freshness"
    total = int(row[0] or 0)
    covered = int(row[1] or 0)
    if total < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {total} in-era contents accessed in last 7d",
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


# ── Metric 3: Topic Card quality (empty-injection detector) ──────────────────


def metric_topic_card_quality(conn: sqlite3.Connection) -> MetricResult:
    """Share of active topic_attrs rows whose value is structurally empty.

    Catches the worst failure mode the other metrics miss: `extract_content`
    runs, the row writes, but the value is `""` / `"N/A"` / whitespace. The
    front door injects a syntactically valid but semantically empty card and
    every coverage / currency check happily reports green.
    """
    row = conn.execute(
        f"""
        SELECT
          COUNT(*) AS total,
          SUM(CASE WHEN LENGTH(TRIM(value)) < {_MIN_TOPIC_VALUE_LEN} THEN 1 ELSE 0 END) AS empty
        FROM topic_attrs
        WHERE valid_to IS NULL
        """
    ).fetchone()
    name = "topic_card_quality"
    total = int(row[0] or 0)
    empty = int(row[1] or 0)
    if total < _MIN_SAMPLE:
        return MetricResult(
            name, Status.OK, None,
            f"skipped — only {total} active topic_attrs rows",
        )
    empty_pct = 100.0 * empty / total
    ceiling = TOPIC_CARD_EMPTY_CEILING_PCT
    if empty_pct > ceiling:
        return MetricResult(
            name, Status.BREACH, empty_pct,
            f"{empty}/{total} active rows have value <{_MIN_TOPIC_VALUE_LEN}ch "
            f"({empty_pct:.0f}%) — above {ceiling:.0f}% ceiling",
        )
    return MetricResult(
        name, Status.OK, empty_pct,
        f"{empty}/{total} short-value rows ({empty_pct:.0f}%)",
    )


# ── Metric 4: Policy intent diversity ────────────────────────────────────────


def metric_policy_intent_diversity(conn: sqlite3.Connection) -> MetricResult:
    """Dominant intent share over the last 100 recent (≤30d) policy_log rows.

    Catches intent-classifier collapse — the policy-side equivalent of the
    legacy Bug-#1 lens default. The 30d time-bound keeps a vacation-stale
    window from masking a fresh collapse on this week's turns.
    """
    rows = conn.execute(
        """
        SELECT intent, COUNT(*) AS c FROM (
          SELECT intent FROM policy_log
          WHERE timestamp >= datetime('now', '-30 days')
          ORDER BY id DESC LIMIT 100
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
            f"skipped — only {total} policy_log rows in last 30d",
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


# One-line "what this metric catches" prefix shown alongside each result so
# the report is self-explanatory without consulting docs.
_METRIC_BLURB: dict[str, str] = {
    "policy_log_freshness": (
        "% of last-7d sessions with no policy_log row written — catches a "
        "silent response-policy classifier drop-out"
    ),
    "topic_freshness": (
        "% of last-7d-accessed in-pipeline-era contents that have an active "
        "Topic Card — catches extraction-pipeline regressions"
    ),
    "topic_card_quality": (
        "% of active topic_attrs rows with TRIM(value) < 10 chars — catches "
        "semantically-empty Topic Cards injected at the front door"
    ),
    "policy_intent_diversity": (
        "dominant-intent share over the last 100 recent (≤30d) policy_log "
        "rows — catches intent-classifier collapse"
    ),
}

_METRIC_ORDER: dict[str, int] = {
    "policy_log_freshness": 0,
    "topic_freshness": 1,
    "topic_card_quality": 2,
    "policy_intent_diversity": 3,
}


def _format_block(r: MetricResult) -> str:
    blurb = _METRIC_BLURB.get(r.name, "")
    header = f"{r.status.value:6} {r.name}"
    return f"{header}\n  what: {blurb}\n  read: {r.message}"


def main() -> int:
    sessions_db = _sessions_db_path()
    raw_store_db = _raw_store_db_path()

    results: list[MetricResult] = []
    with sqlite3.connect(sessions_db) as sconn:
        results.append(metric_policy_log_freshness(sconn))
        results.append(metric_policy_intent_diversity(sconn))
    with sqlite3.connect(raw_store_db) as rconn:
        results.append(metric_topic_freshness(rconn))
        results.append(metric_topic_card_quality(rconn))

    results.sort(key=lambda r: _METRIC_ORDER[r.name])

    print("Front-door substrate health")
    print(f"  sessions.db:  {sessions_db}")
    print(f"  raw_store.db: {raw_store_db}")
    print()
    for r in results:
        print(_format_block(r))
        print()

    if any(r.status == Status.BREACH for r in results):
        return 2
    if any(r.status == Status.WARN for r in results):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
