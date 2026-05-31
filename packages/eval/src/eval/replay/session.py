# eval/replay/session.py
# Faithful loader for a recorded voice-agent session. Joins
# sessions.db (turns + policy_log + profile_attrs) with raw_store.db
# (topic_attrs via get_topic_card) and reconstructs the per-turn
# context the agent saw — point-in-time Profile Card, current Topic
# Card for the active content, ResponsePolicy rebuilt from policy_log.
#
# The composers are NOT reimplemented here — callers go through
# `core.prompts.composers` (same module the agent calls) so a prompt
# contract change in production is automatically reflected in replay.

import logging
import sqlite3

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from core.prompts.assembly import PriorSummary, build_session_prefix
from core.prompts.composers import ResponsePolicy
from knowledge.session_store import get_recent_sessions
from knowledge.store import get_topic_card

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SessionMetadata:
    session_id: str
    started_at: str
    summary: str | None
    main_agent_prompt_label: str | None


@dataclass(frozen=True)
class SessionContext:
    """Pre-turn context production injects ONCE at session start.

    Matches services/agent/src/agent/memory/context.py:build_chat_context
    semantics: up to 3 recent prior-session summaries plus a timestamp
    pinned at session start. Both messages emitted with role="assistant"
    per production's cache-contract choice. The timestamp uses this
    session's recorded `started_at` (not `datetime.now`) so replays
    of historic sessions stay faithful.
    """

    summaries_message: str | None
    timestamp_message: str


@dataclass(frozen=True)
class ReplayTurn:
    """One user turn from a recorded session, with everything needed to
    rebuild the system-message stack the agent saw at that point.

    `recorded_response` is the join of all assistant turns between this
    user turn and the next — i.e. what the agent actually replied with
    in production. Use it as the third column in A/B renders and as the
    history we feed back to candidate prompts so they share context.
    """

    id: str  # f"turn_{db_id}" — stable across re-runs
    ordinal: int  # 0-based user-turn index in the session
    user_text: str
    topic_content_id: str | None
    topic_prompt_label: str | None  # extraction prompt that produced the card
    topic_card: dict[str, str | list[str]]  # empty when no active content
    profile_card: dict[str, str]  # point-in-time at session start
    policy: ResponsePolicy
    intent: str | None
    recorded_response: str  # joined assistant turns until next user turn
    lens_message: str | None = None  # None today (lens disabled); reserved for revival


class SessionReplay:
    """Open a recorded session for faithful replay.

    Two SQLite paths are mandatory — replay never reads from any
    process-global default. This is so notebooks targeting prod data
    and tests targeting fixtures share one code path.
    """

    def __init__(
        self,
        session_id: str,
        *,
        sessions_db_path: Path,
        raw_store_db_path: Path,
        user_subject: str = "user",
    ) -> None:
        self.session_id = session_id
        self.sessions_db_path = Path(sessions_db_path)
        self.raw_store_db_path = Path(raw_store_db_path)
        self.user_subject = user_subject

    def effective_prompt_label(self) -> str:
        """Return the prompt label to use for replay.

        When the session carries a `main_agent_prompt_label`, return it
        unchanged. When it's NULL (sessions predating PR #311 / 2026-05-22
        when the label column landed), default to `v1` — the first labelled
        prompt, historically faithful for unlabeled sessions — and emit a
        warning so the notebook author sees what's happening.

        Replay against an unlabeled session may be unfaithful by 30-50
        percentage points on lock-rate if the live agent ran a prompt body
        that has since drifted from today's v1.md.
        """
        label = self.metadata().main_agent_prompt_label
        if label is None:
            logger.warning(
                "Session %s has no main_agent_prompt_label (predates "
                "PR #311 / 2026-05-22). Defaulting to v1 for replay. If the "
                "live agent ran a different prompt body, replay may be "
                "unfaithful by 30-50 percentage points on lock-rate.",
                self.session_id,
            )
            return "v1"
        return label

    def metadata(self) -> SessionMetadata:
        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT session_id, started_at, summary, main_agent_prompt_label "
                "FROM sessions WHERE session_id = ?",
                (self.session_id,),
            ).fetchone()
        if row is None:
            raise LookupError(
                f"session {self.session_id!r} not in {self.sessions_db_path}"
            )
        return SessionMetadata(
            session_id=row["session_id"],
            started_at=row["started_at"],
            summary=row["summary"],
            main_agent_prompt_label=row["main_agent_prompt_label"],
        )

    def session_context(self) -> SessionContext:
        """Reconstruct the session-rejoin block production injected at session start.

        Mirrors `services/agent/src/agent/memory/context.py:build_chat_context`:
        pulls up to 3 prior sessions whose `started_at` precedes this session
        and whose `summary` is non-null, formats them into a single assistant
        message, and produces a timestamp pinned at this session's `started_at`
        (NOT `datetime.now`, which would invalidate replay).

        Returns a `SessionContext` whose `summaries_message` is `None` when no
        prior summaries exist (first session of the user).
        """
        meta = self.metadata()
        started = datetime.fromisoformat(meta.started_at)
        # Single source of truth: same loader prod uses, with `before=` filter
        # so replay never sees sessions newer than the target.
        recent = get_recent_sessions(
            limit=3,
            db_path=self.sessions_db_path,
            before=started,
        )
        summaries = [
            PriorSummary(started_at=s.started_at, summary=s.summary)
            for s in recent
            if s.summary
        ]
        prefix = build_session_prefix(summaries, started)
        summaries_message = next(
            (m["content"] for m in prefix if m["content"].startswith("Previous")),
            None,
        )
        timestamp_message = next(
            m["content"] for m in prefix if m["content"].startswith("Current date")
        )
        return SessionContext(
            summaries_message=summaries_message,
            timestamp_message=timestamp_message,
        )

    def profile_card_at(self, when: str) -> dict[str, str]:
        """Profile Card as it was at `when` (ISO 8601 string).

        Matches the SCD-2 semantics used in production: `valid_from <= when`
        and `valid_to IS NULL OR valid_to > when`.
        """
        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT attribute, value FROM profile_attrs "
                "WHERE user_subject = ? "
                "  AND valid_from <= ? "
                "  AND (valid_to IS NULL OR valid_to > ?)",
                (self.user_subject, when, when),
            ).fetchall()
        return {r["attribute"]: r["value"] for r in rows}

    def turns_with_tool_results(self) -> list[dict]:
        """Walk `sessions.db.turns` row-by-row, surfacing `tool_call_id`.

        For post-_MIGRATE_TURNS_V2 sessions, role='tool_call' and role='tool'
        rows share a `tool_call_id`; the caller pairs them by id without
        cross-table joins. Legacy rows return `tool_call_id = None` and the
        caller falls back to the original `raw_store` reconstruction.
        """
        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT id, role, content, timestamp, tool_call_id "
                "FROM turns WHERE session_id = ? ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def turns(self, *, limit: int | None = None) -> list[ReplayTurn]:
        """Load every user turn with its full per-turn context.

        Joins policy_log to user turns by ordinal index (the same way
        production writes them — one policy_log row per user turn). The
        Topic Card is freshly fetched per turn from raw_store.db so
        replays always see the card as it stands today (acceptable in
        practice — Topic Cards rarely move, and historic-card replay
        would need its own snapshot machinery).
        """
        meta = self.metadata()
        profile_card = self.profile_card_at(meta.started_at)

        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            all_turns = con.execute(
                "SELECT id, role, content FROM turns "
                "WHERE session_id = ? AND content IS NOT NULL "
                "ORDER BY id ASC",
                (self.session_id,),
            ).fetchall()
            policy_rows = con.execute(
                "SELECT turn_index, intent, opening_angle, hook_anchor, "
                "       next_move_type, topic_content_id, topic_prompt_label "
                "FROM policy_log WHERE session_id = ? ORDER BY turn_index ASC",
                (self.session_id,),
            ).fetchall()

        user_indices = [i for i, t in enumerate(all_turns) if t["role"] == "user"]
        if limit is not None:
            user_indices = user_indices[:limit]

        out: list[ReplayTurn] = []
        for ord_i, ti in enumerate(user_indices):
            if ord_i >= len(policy_rows):
                break
            t = all_turns[ti]
            if not t["content"] or not t["content"].strip():
                continue
            p = policy_rows[ord_i]

            recorded = _join_assistant_responses(all_turns, ti, user_indices, ord_i)

            topic_content_id = p["topic_content_id"]
            topic_card: dict[str, str | list[str]] = (
                get_topic_card(topic_content_id, db_path=self.raw_store_db_path)
                if topic_content_id
                else {}
            )

            policy = ResponsePolicy(
                opening_angle=p["opening_angle"] or "explain",
                hook_anchor=p["hook_anchor"] or "",
                next_move_type=p["next_move_type"] or "paraphrase_check",
                topic_content_id=topic_content_id,
            )

            out.append(
                ReplayTurn(
                    id=f"turn_{t['id']}",
                    ordinal=ord_i,
                    user_text=t["content"].strip(),
                    topic_content_id=topic_content_id,
                    topic_prompt_label=p["topic_prompt_label"],
                    topic_card=topic_card,
                    profile_card=profile_card,
                    policy=policy,
                    intent=p["intent"],
                    recorded_response=recorded,
                )
            )
        return out


def _join_assistant_responses(
    all_turns: list[sqlite3.Row],
    user_ti: int,
    user_indices: list[int],
    ord_i: int,
) -> str:
    """Join consecutive assistant turns between this user turn and the next.

    Returns empty string when no assistant content was recorded — caller
    decides whether to display a placeholder.
    """
    next_user_ti = (
        user_indices[ord_i + 1] if ord_i + 1 < len(user_indices) else len(all_turns)
    )
    parts: list[str] = []
    for between in all_turns[user_ti + 1 : next_user_ti]:
        if (
            between["role"] == "assistant"
            and between["content"]
            and between["content"].strip()
        ):
            parts.append(between["content"].strip())
    return "\n\n".join(parts)
