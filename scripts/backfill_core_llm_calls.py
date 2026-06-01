"""Backfill historical core.llm calls into sessions.db.core_llm_calls.

Reconstructs `extract_content` + `ask_about_content` calls from existing
`tool_calls.result` + `raw_store.contents.content_md` + best-effort
`llm_events` joins (±120s window). Filtered to `tool_calls.timestamp <
V032_DEPLOY_TS` so the live sink path (post-v0.33.0) is the source of
truth from then on.

Skips two callers by design:
- `profile_processor`: input snapshot unrecoverable via SCD-2 walk
  against `profile_attrs` joined to `facts` at the historical
  timestamp (~70% fidelity at best; not worth it).
- `summarize`: pre-v0.32.0 the sink wasn't registered in the
  subprocess, so `llm_events` rows for caller='summarize' don't
  exist. The output already lives in `sessions.summary` — the natural
  read path for any consumer.

Idempotent: skips session_ids that already have any pre-deploy row in
`core_llm_calls`. Re-running after a partial run resumes safely.

Usage:
  uv run python scripts/backfill_core_llm_calls.py --dry-run [--limit N]
  uv run python scripts/backfill_core_llm_calls.py --dry-run --limit 3
  uv run python scripts/backfill_core_llm_calls.py        # actual write
"""

import argparse
import json
import re
import sqlite3
import sys

from dataclasses import dataclass
from pathlib import Path

# V0.33.0 deploy cutoff — anything before this is by-definition backfill territory
# (the live sink path didn't exist yet). Replay helper derives `CallSource`
# from this same boundary at read time.
V032_DEPLOY_TS = "2026-06-01T19:10:13Z"

EXTRACTION_WRAPPER_RE = re.compile(r"<extraction>\n?(.*?)\n?</extraction>", re.DOTALL)
CONTENT_ID_PREFIX_RE = re.compile(r"^\[content_id:\s*([^\]]+)\]\s*\n*")

# Tools whose body fires `core.llm.call(caller_name='extract_content')`
EXTRACT_CONTENT_TOOLS = frozenset({"fetch_user_content", "fetch_subscription_item"})
# Tools whose body fires `core.llm.call(caller_name='ask_about_content')`
ASK_ABOUT_TOOLS = frozenset({"ask_about_content"})

# Timestamp-window for joining tool_calls rows to llm_events. llm_events
# fires alongside the sub-agent call which can take seconds; generous
# window accounts for extraction calls that run 30-90s on large PDFs.
LLM_EVENT_WINDOW_S = 120.0


@dataclass
class BackfillRow:
    session_id: str
    caller_name: str
    instruction: str | None
    content: str
    output: str
    model_label: str
    is_fallback: bool
    schema_name: str | None
    prompt_label: str | None
    duration_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    generation_hash: str | None
    timestamp: str


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="Print rows but don't write")
    p.add_argument("--limit", type=int, default=None, help="Cap to first N rows")
    p.add_argument(
        "--sessions-db",
        type=Path,
        default=Path("data/sessions.db"),
        help="Path to sessions.db",
    )
    p.add_argument(
        "--raw-store-db",
        type=Path,
        default=Path("data/raw_store.db"),
        help="Path to raw_store.db",
    )
    return p.parse_args()


def _ts_to_epoch(ts: str) -> float:
    """ISO 8601 → epoch seconds for proximity math."""
    from datetime import datetime

    return datetime.fromisoformat(ts).timestamp()


def _nearest_llm_event(
    sess_conn: sqlite3.Connection,
    session_id: str,
    turn_ts: str,
) -> dict | None:
    """Find the llm_events row closest in time to this turn.

    Caveat: there's no caller_name column on llm_events, so we pick the
    nearest event within a window. False positives are possible if
    multiple sub-agent calls fire close in time; tighten window if it
    matters.
    """
    turn_epoch = _ts_to_epoch(turn_ts)
    rows = sess_conn.execute(
        """
        SELECT model_label, is_fallback, total_ms, input_tokens, output_tokens, timestamp
        FROM llm_events
        WHERE session_id = ?
        ORDER BY id
        """,
        (session_id,),
    ).fetchall()
    best = None
    best_delta = None
    for r in rows:
        delta = abs(_ts_to_epoch(r[5]) - turn_epoch)
        if delta > LLM_EVENT_WINDOW_S:
            continue
        if best_delta is None or delta < best_delta:
            best = {
                "model_label": r[0],
                "is_fallback": bool(r[1]),
                "duration_ms": r[2],
                "input_tokens": r[3],
                "output_tokens": r[4],
            }
            best_delta = delta
    return best


def _lookup_raw_content(
    raw_conn: sqlite3.Connection,
    content_id: str,
) -> str | None:
    row = raw_conn.execute(
        "SELECT content_md FROM contents WHERE content_id = ?",
        (content_id,),
    ).fetchone()
    return row[0] if row else None


def _build_extract_content_row(
    sess_conn: sqlite3.Connection,
    raw_conn: sqlite3.Connection,
    tc_id: int,
    session_id: str,
    tool_result: str,
    tool_ts: str,
) -> BackfillRow | None:
    """Parse a `[content_id: ...]<extraction>...</extraction>` tool_calls.result
    into a BackfillRow for caller='extract_content'."""
    prefix_match = CONTENT_ID_PREFIX_RE.match(tool_result)
    if not prefix_match:
        return None
    content_id = prefix_match.group(1).strip()

    wrapper_match = EXTRACTION_WRAPPER_RE.search(tool_result)
    if not wrapper_match:
        # Has prefix but no extraction wrapper — short-content skip path
        # (MIN_EXTRACTION_CHARS). No core.llm.call fired.
        return None
    output = wrapper_match.group(1).strip()

    raw_content = _lookup_raw_content(raw_conn, content_id)
    if raw_content is None:
        sys.stderr.write(
            f"WARN tool_call {tc_id}: content_id {content_id!r} not in raw_store.contents — skip\n"
        )
        return None

    llm_event = _nearest_llm_event(sess_conn, session_id, tool_ts) or {}

    return BackfillRow(
        session_id=session_id,
        caller_name="extract_content",
        instruction=None,  # honest: current-code falsification avoided
        content=raw_content,
        output=output,
        model_label=llm_event.get("model_label") or "unknown",
        is_fallback=llm_event.get("is_fallback", False),
        schema_name=None,
        prompt_label=None,
        duration_ms=llm_event.get("duration_ms"),
        input_tokens=llm_event.get("input_tokens"),
        output_tokens=llm_event.get("output_tokens"),
        cached_tokens=None,
        generation_hash=None,
        timestamp=tool_ts,
    )


def _build_ask_about_content_row(
    sess_conn: sqlite3.Connection,
    raw_conn: sqlite3.Connection,
    tc_id: int,
    session_id: str,
    tool_result: str,
    tool_ts: str,
    tool_args_json: str,
) -> BackfillRow | None:
    """Build a BackfillRow for caller='ask_about_content' from the tool_calls
    row directly: result IS the LLM answer (no wrapper); arguments JSON
    carries content_id + question."""
    try:
        args = json.loads(tool_args_json)
    except (ValueError, TypeError):
        sys.stderr.write(
            f"WARN tool_call {tc_id}: ask_about_content args not JSON — skip\n"
        )
        return None
    content_id = args.get("content_id")
    if not content_id:
        return None

    raw_content = _lookup_raw_content(raw_conn, content_id)
    if raw_content is None:
        sys.stderr.write(
            f"WARN tool_call {tc_id}: content_id {content_id!r} not in raw_store.contents — skip\n"
        )
        return None

    llm_event = _nearest_llm_event(sess_conn, session_id, tool_ts) or {}

    return BackfillRow(
        session_id=session_id,
        caller_name="ask_about_content",
        instruction=None,
        content=raw_content,
        output=tool_result.strip(),
        model_label=llm_event.get("model_label") or "unknown",
        is_fallback=llm_event.get("is_fallback", False),
        schema_name=None,
        prompt_label=None,
        duration_ms=llm_event.get("duration_ms"),
        input_tokens=llm_event.get("input_tokens"),
        output_tokens=llm_event.get("output_tokens"),
        cached_tokens=None,
        generation_hash=None,
        timestamp=tool_ts,
    )


def _session_already_backfilled(
    sess_conn: sqlite3.Connection, session_id: str
) -> bool:
    """Check whether the session has any row in core_llm_calls with a
    pre-deploy timestamp. If yes, treat as already backfilled and skip."""
    row = sess_conn.execute(
        """
        SELECT 1 FROM core_llm_calls
        WHERE session_id = ? AND timestamp < ?
        LIMIT 1
        """,
        (session_id, V032_DEPLOY_TS),
    ).fetchone()
    return row is not None


def iter_candidate_tool_calls(sess_conn: sqlite3.Connection):
    """Yield (tc_id, session_id, tool_name, arguments, result, timestamp) for
    every tool_calls row whose timestamp is pre-deploy AND whose tool_name
    fires a `core.llm.call` (extract_content or ask_about_content path)."""
    all_tools = EXTRACT_CONTENT_TOOLS | ASK_ABOUT_TOOLS
    placeholders = ",".join("?" * len(all_tools))
    yield from sess_conn.execute(
        f"""
        SELECT id, session_id, tool_name, arguments, result, timestamp
        FROM tool_calls
        WHERE timestamp < ?
          AND tool_name IN ({placeholders})
          AND length(coalesce(result, '')) > 0
          AND is_error = 0
        ORDER BY id
        """,
        (V032_DEPLOY_TS, *all_tools),
    )


def main() -> int:
    args = _parse_args()

    if not args.sessions_db.exists():
        sys.exit(f"sessions.db not found at {args.sessions_db}")
    if not args.raw_store_db.exists():
        sys.exit(f"raw_store.db not found at {args.raw_store_db}")

    # Ensure core_llm_calls table exists before the idempotency check.
    # session_store._connect runs the CREATE TABLE IF NOT EXISTS DDL on
    # first open against this DB path.
    from knowledge import session_store

    with session_store._connect(args.sessions_db):
        pass

    sess_conn = sqlite3.connect(args.sessions_db)
    raw_conn = sqlite3.connect(args.raw_store_db)

    skipped_sessions: set[str] = set()
    rows_to_write: list[BackfillRow] = []
    n_seen = 0
    n_skipped_short = 0
    n_skipped_other = 0
    per_caller_counts: dict[str, int] = {}

    for tc_id, session_id, tool_name, tool_args, tool_result, tool_ts in iter_candidate_tool_calls(
        sess_conn
    ):
        n_seen += 1
        if session_id in skipped_sessions:
            continue
        if _session_already_backfilled(sess_conn, session_id):
            skipped_sessions.add(session_id)
            continue

        row: BackfillRow | None
        if tool_name in EXTRACT_CONTENT_TOOLS:
            row = _build_extract_content_row(
                sess_conn, raw_conn, tc_id, session_id, tool_result, tool_ts
            )
            if row is None:
                n_skipped_short += 1
                continue
        elif tool_name in ASK_ABOUT_TOOLS:
            row = _build_ask_about_content_row(
                sess_conn,
                raw_conn,
                tc_id,
                session_id,
                tool_result,
                tool_ts,
                tool_args or "{}",
            )
            if row is None:
                n_skipped_other += 1
                continue
        else:
            n_skipped_other += 1
            continue

        rows_to_write.append(row)
        per_caller_counts[row.caller_name] = per_caller_counts.get(row.caller_name, 0) + 1
        if args.limit is not None and len(rows_to_write) >= args.limit:
            break

    print(f"# scanned {n_seen} pre-deploy tool_calls rows (extract/ask paths)")
    print(f"# skipped {n_skipped_short} (no extraction wrapper / short content)")
    print(f"# skipped {n_skipped_other} (unrecoverable: missing args / raw content)")
    print(f"# skipped {len(skipped_sessions)} sessions (already backfilled)")
    print(f"# would write {len(rows_to_write)} rows")
    for caller, n in sorted(per_caller_counts.items()):
        print(f"#   {caller}: {n}")

    if args.dry_run:
        for r in rows_to_write[:10]:
            print(
                f"  turn-ts={r.timestamp} session={r.session_id} "
                f"caller={r.caller_name} content_len={len(r.content)} "
                f"output_len={len(r.output)} model={r.model_label}"
            )
        return 0

    for r in rows_to_write:
        session_store.append_core_llm_call(
            session_id=r.session_id,
            caller_name=r.caller_name,
            instruction=r.instruction,
            content=r.content,
            output=r.output,
            model_label=r.model_label,
            is_fallback=r.is_fallback,
            schema_name=r.schema_name,
            prompt_label=r.prompt_label,
            duration_ms=r.duration_ms,
            input_tokens=r.input_tokens,
            output_tokens=r.output_tokens,
            cached_tokens=r.cached_tokens,
            generation_hash=r.generation_hash,
            timestamp=r.timestamp,
            db_path=args.sessions_db,
        )

    print(f"wrote {len(rows_to_write)} rows to core_llm_calls")
    return 0


if __name__ == "__main__":
    sys.exit(main())
