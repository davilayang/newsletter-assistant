# eval/session_replays/sub_agent_lookup.py
#
# Single-table read helper over `sessions.db.core_llm_calls`. Replaces the
# wrapper-regex / cross-DB-join pattern that notebooks used pre-v0.33.0
# (parse `[content_id: ...]` prefix + strip `<extraction>…</extraction>`
# from legacy tool-result transcript rows + join `corpus.contents.content_md`).
#
# Returns `(row, source)` where source is derived at read time from the
# row's timestamp against V032_DEPLOY_TS — no `source` column on the
# table. See decisions logged in Knowledge OS - Decisions (2026-06-01).

from enum import Enum
from pathlib import Path

from knowledge.session_store import CoreLLMCallRow, get_core_llm_calls

# PR #353 merge commit `ea30873b` — the deploy that introduced the live
# sink path. Rows with timestamp >= this constant were written live;
# rows below were inserted by `scripts/backfill_core_llm_calls.py`
# against historical `tool_calls` data. Replay treats the two paths
# differently only for notebook-UI provenance badging.
V032_DEPLOY_TS = "2026-06-01T19:10:13+00:00"


class CallSource(str, Enum):
    """Provenance of a `core_llm_calls` row.

    LIVE: written by the `_emit_telemetry` sink at call time. All fields
        populated from real call context (including `instruction`,
        `generation_hash`, `cached_tokens` when applicable).
    BACKFILLED: written by `scripts/backfill_core_llm_calls.py` against
        historical `tool_calls.result`. `instruction`, `generation_hash`,
        and `cached_tokens` left NULL (current-code falsification avoided).
        For caller='ask_about_content' pre-2026-04-27, `output` may be
        truncated to 500 chars by the historical tool-result truncation
        policy — check `length(output)` if fidelity-critical.
    """

    LIVE = "live"
    BACKFILLED = "backfilled"


def _classify(row: CoreLLMCallRow) -> CallSource:
    """Per-row provenance from timestamp alone — no DB column required."""
    return (
        CallSource.LIVE
        if row.timestamp.isoformat() >= V032_DEPLOY_TS
        else CallSource.BACKFILLED
    )


class CoreLLMCallNotFound(LookupError):
    """Raised when a strict lookup against a modern session yields no row.

    A modern session (started after `V032_DEPLOY_TS`) running a fetch /
    drill-in / regen tool SHOULD produce a `core_llm_calls` row via the
    live sink. Missing rows indicate either (a) the sink failed to write
    — investigate the tracing audit — or (b) the caller never actually
    ran (e.g. fetch returned short content, extraction skipped).
    """


def get_core_llm_call(
    session_id: str,
    *,
    caller_name: str = "extract_content",
    turn_index: int = 0,
    db_path: Path | None = None,
    strict_modern: bool = True,
) -> tuple[CoreLLMCallRow, CallSource] | None:
    """Return the Nth `(row, source)` pair for `(session_id, caller_name)`.

    `turn_index` is the ordinal position within the session+caller — 0
    selects the first call (extraction on first fetch), 1 the second, etc.
    Rows are returned in `id` order (insertion order, which matches call
    order for the live path and timestamp order for backfilled rows).

    `strict_modern`: when True (default) AND the session was started
    post-`V032_DEPLOY_TS`, raise `CoreLLMCallNotFound` on a missing row.
    Surfaces broken sink writes immediately rather than silently
    returning None. Set False for callers that genuinely tolerate
    missing rows (e.g. a "dump everything available" notebook).

    Returns None when:
    - The session predates `V032_DEPLOY_TS` AND has no backfilled row
      for this caller (e.g. profile_processor / summarize were
      intentionally skipped by the backfill).
    - No row exists AND `strict_modern=False` AND the session is modern.
    """
    rows = get_core_llm_calls(session_id, caller_name=caller_name, db_path=db_path)
    if turn_index < len(rows):
        row = rows[turn_index]
        return row, _classify(row)
    if strict_modern and _is_modern_session(session_id, db_path=db_path):
        raise CoreLLMCallNotFound(
            f"session {session_id!r} (modern) has no row for "
            f"caller_name={caller_name!r} turn_index={turn_index} — "
            f"sink-write loss; check the tracing audit"
        )
    return None


def _is_modern_session(session_id: str, *, db_path: Path | None = None) -> bool:
    """A session is 'modern' when started post-`V032_DEPLOY_TS`.

    Used by the strict-mode check. Reads `sessions.started_at` — a
    modern session that completed but produced no core_llm_calls
    rows for a caller that DID fire is a sink-write loss worth
    raising on.
    """
    from knowledge.session_store import get_session

    sess = get_session(session_id, db_path=db_path)
    if sess is None:
        return False
    return sess.started_at.isoformat() >= V032_DEPLOY_TS
