# eval/session_replays/session.py
# Faithful loader for a recorded voice-agent session. Joins
# sessions.db (turns + policy_log + profile_attrs) with corpus.db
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

from core.config import settings
from core.prompts.assembly import PriorSummary, build_session_prefix
from core.prompts.composers import ResponsePolicy
from knowledge import session_store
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
    """Pre-turn context pinned ONCE at session start.

    Replay deliberately retains the up-to-3 prior-session-summaries +
    timestamp shape so it can A/B summaries-on vs -off against historic
    sessions. Production's build_chat_context now injects timestamp-only
    (the summary injection was removed in the session-memory redesign
    Phase 0) — so an on-summaries replay reconstructs the *former*
    production prefix, not today's. Both messages emit with
    role="assistant" per the cache-contract choice; the timestamp uses
    this session's recorded `started_at` (not `datetime.now`) so replays
    of historic sessions stay faithful.
    """

    summaries_message: str | None
    timestamp_message: str


@dataclass(frozen=True)
class PreflightContentStatus:
    """One content_id's freshness check."""

    content_id: str
    topic_card_rows: int  # rows in corpus.topic_attrs (valid_to IS NULL)
    latest_generated_at: str | None
    ok: bool  # populated and not deprecated


@dataclass(frozen=True)
class PreflightReport:
    """Summary of `SessionReplay.preflight()` — workbench data-integrity check.

    Caller pattern:

        report = replay.preflight(render_window=(28, 34))
        report.raise_if_not_ok()  # or report.print_summary() for visual

    Designed for the failure mode that bit the entity-list experiment on
    2026-06-17: replay ran against a `/tmp/prod_*.db` dump frozen 36min
    before the bug content's Topic Card was written, producing empty
    Topic Cards in replay. Two full A/B rounds (~hundreds of API calls)
    drew false negative conclusions. Preflight makes the staleness loud
    before the experiment burns budget.
    """

    session_id: str
    sessions_started_at: str
    corpus_latest: str | None
    content_statuses: tuple[PreflightContentStatus, ...]

    @property
    def ok(self) -> bool:
        """True when every content_id in the slice has a populated Topic Card.

        Empty `content_statuses` (the slice walks no turns with
        `topic_content_id`, e.g. zero fetches in the render window)
        returns `True` — vacuously clean, nothing to validate. Callers
        worried about silently checking nothing should inspect
        `len(content_statuses)` directly.
        """
        return all(s.ok for s in self.content_statuses)

    @property
    def stale_vs_session(self) -> bool:
        """True when corpus's freshest row predates the session start.

        Useful proxy for "this dump was taken before the session's
        topic_card was written". Not authoritative — a session can fire
        before its topic_card lands (extraction is async). But a `True`
        here is a strong signal the dump is old.
        """
        if not self.corpus_latest:
            return True
        return self.corpus_latest < self.sessions_started_at

    def print_summary(self) -> None:
        """Human-readable summary — call from notebook cells."""
        print(f"PreflightReport — session {self.session_id}")
        print(f"  session started:      {self.sessions_started_at}")
        print(f"  corpus latest:     {self.corpus_latest or '(empty)'}")
        if self.stale_vs_session:
            print(
                "  ⚠️  corpus appears STALE vs session "
                "(dump may predate Topic Card writes)"
            )
        print(f"  content statuses ({len(self.content_statuses)}):")
        for s in self.content_statuses:
            mark = "✅" if s.ok else "❌"
            print(
                f"    {mark} {s.content_id}: rows={s.topic_card_rows} "
                f"latest={s.latest_generated_at or '(none)'}"
            )
        print(f"  overall: {'OK' if self.ok else 'FAIL — see ❌ rows above'}")

    def raise_if_not_ok(self) -> None:
        """Raise PreflightFailure when any content_id has empty Topic Card."""
        if self.ok:
            return
        broken = [s for s in self.content_statuses if not s.ok]
        msg = (
            f"PreflightFailure: {len(broken)} content_id(s) have empty "
            f"Topic Card in {len(self.content_statuses)} required. "
            "This usually means the corpus DB is stale or the sub-agent "
            "extraction hasn't run for these content_ids yet. Refresh the "
            "DB from prod (datasette or tailnet) or pick a different session. "
            "Empty: " + ", ".join(s.content_id for s in broken)
        )
        if self.stale_vs_session:
            msg += (
                f"\n\nFreshness check: corpus latest "
                f"({self.corpus_latest}) predates session start "
                f"({self.sessions_started_at}) — strongly suggests stale dump."
            )
        raise PreflightFailure(msg)


class PreflightFailure(RuntimeError):
    """Raised by `PreflightReport.raise_if_not_ok()` when data integrity fails."""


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
        corpus_db_path: Path,
        user_model_db_path: Path | None = None,
        user_subject: str = "user",
    ) -> None:
        self.session_id = session_id
        self.sessions_db_path = Path(sessions_db_path)
        self.corpus_db_path = Path(corpus_db_path)
        # Default: sibling user_model.db next to sessions.db (post-Phase-2
        # layout); profile_card_at falls back to sessions.db when it's absent.
        self.user_model_db_path = (
            Path(user_model_db_path)
            if user_model_db_path is not None
            else self.sessions_db_path.parent / "user_model.db"
        )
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

        Reads user_model.db when given (post-Phase-2 layout); falls back to
        sessions.db for pre-migration snapshots that still carry the table.
        """
        db = self.sessions_db_path
        if self.user_model_db_path.exists():
            db = self.user_model_db_path
        # Provenance is implicit (sibling default) — name the resolved source so
        # a replay against an archived sessions.db snapshot with a newer
        # user_model.db sibling doesn't silently reconstruct the wrong card.
        logger.info("profile_card_at: reading profile_attrs from %s", db)
        with sqlite3.connect(db) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT attribute, value FROM profile_attrs "
                "WHERE user_subject = ? "
                "  AND valid_from <= ? "
                "  AND (valid_to IS NULL OR valid_to > ?)",
                (self.user_subject, when, when),
            ).fetchall()
        return {r["attribute"]: r["value"] for r in rows}

    def preflight(
        self,
        *,
        render_window: tuple[int, int] | None = None,
        limit: int | None = None,
    ) -> PreflightReport:
        """Verify the data this experiment needs is actually populated.

        Walks the user turns (clipped to `render_window` if given as
        `(from_ordinal, to_ordinal)`, otherwise the whole session up to
        `limit`) and for each unique `topic_content_id`, checks that
        `corpus.topic_attrs` has at least one active row (`valid_to IS
        NULL`). Also reports `corpus`'s freshest `generated_at` so
        callers can spot stale prod-dump conditions.

        Use BEFORE running A/B variants — it's the cheapest catch for
        the "ran against degenerate Topic Card" failure mode.
        """
        meta = self.metadata()
        turns = self.turns(limit=limit)
        if render_window:
            lo, hi = render_window
            turns = [t for t in turns if lo <= t.ordinal <= hi]

        seen: dict[str, None] = {}
        for t in turns:
            cid = t.topic_content_id
            if cid and cid not in seen:
                seen[cid] = None
        content_ids = list(seen.keys())

        with sqlite3.connect(self.corpus_db_path) as con:
            con.row_factory = sqlite3.Row
            raw_latest_row = con.execute(
                "SELECT MAX(generated_at) AS m FROM topic_attrs"
            ).fetchone()
            raw_latest = raw_latest_row["m"] if raw_latest_row else None

            statuses: list[PreflightContentStatus] = []
            for cid in content_ids:
                rows = con.execute(
                    "SELECT COUNT(*) AS n, MAX(generated_at) AS latest "
                    "FROM topic_attrs "
                    "WHERE content_id = ? AND valid_to IS NULL",
                    (cid,),
                ).fetchone()
                n = rows["n"] if rows else 0
                latest = rows["latest"] if rows else None
                statuses.append(
                    PreflightContentStatus(
                        content_id=cid,
                        topic_card_rows=n,
                        latest_generated_at=latest,
                        ok=n > 0,
                    )
                )
        return PreflightReport(
            session_id=self.session_id,
            sessions_started_at=meta.started_at,
            corpus_latest=raw_latest,
            content_statuses=tuple(statuses),
        )

    def turns_with_tool_results(self) -> list[dict]:
        """Walk the session's legacy-shaped turn rows, surfacing `tool_call_id`.

        Reconstructed from `events` + `tool_calls` via
        `session_store.get_session_turns` (the `turns` table is gone —
        pre-cutover sessions are backfilled into `events` by
        scripts/migrate_sessions_events.py). role='tool_call' and role='tool'
        rows share a `tool_call_id`; the caller pairs them by id without
        cross-table joins. Rows whose original call never persisted a
        provider id return `tool_call_id = None` and the caller falls back
        to the original `corpus` reconstruction.
        """
        return [
            {
                "id": t.id,
                "role": t.role,
                "content": t.content,
                "timestamp": t.timestamp.isoformat(),
                "tool_call_id": t.tool_call_id,
            }
            for t in session_store.get_session_turns(
                self.session_id, db_path=self.sessions_db_path
            )
        ]

    def production_messages(self, prompt_body: str, *, before_seq: int) -> list[dict]:
        """What production's main-agent ChatContext held just before the event
        at `before_seq` was generated, in the shape `build_chat_ctx` accepts.

        Mirrors `agent.memory.build_chat_context` (system prompt, then a
        timestamp-only prefix pinned at the session's start) followed by every
        main-agent event before the cutoff. Each tool call gets an assistant
        item of its own, as production's context holds it: the text spoken just
        before a call is usually a tool's `session.say()` filler, not part of
        the call's generation; a call's own filler moves after it. A parallel batch shares `group_id`, so its
        calls stay on one assistant item with all outputs after. Coach events are skipped: the coach task runs its own
        context. The event log keeps no interruption flag, so an interrupted
        reply appears as the truncated text the context kept.
        """
        if settings.inject_topic_card or settings.inject_profile_card:
            raise NotImplementedError(
                "production_messages does not place per-turn cards; "
                "unset INJECT_TOPIC_CARD / INJECT_PROFILE_CARD"
            )
        started = datetime.fromisoformat(self.metadata().started_at)
        messages: list[dict] = [{"role": "system", "content": prompt_body}]
        messages.extend(build_session_prefix([], started))

        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT e.seq, e.type, e.content, e.group_id, tc.tool_name, "
                "       tc.arguments, tc.result, tc.is_error, tc.provider_call_id "
                "FROM events e LEFT JOIN tool_calls tc ON e.tool_call_ref = tc.id "
                "WHERE e.session_id = ? AND e.seq < ? "
                "  AND (e.agent IS NULL OR e.agent != 'coach') "
                "ORDER BY e.seq",
                (self.session_id, before_seq),
            ).fetchall()

        outputs: list[dict] = []
        batch: str | None = None
        for r in rows:
            if r["type"] == "tool_result":
                out = {
                    "role": "tool",
                    "tool_call_id": r["provider_call_id"],
                    "content": r["result"] or "",
                }
                if r["is_error"]:
                    out["is_error"] = True
                outputs.append(out)
                continue
            if r["type"] == "tool_call":
                if not r["provider_call_id"]:
                    raise ValueError(
                        f"tool_call at seq {r['seq']} has no provider_call_id; "
                        "its output cannot be paired"
                    )
                call = {
                    "id": r["provider_call_id"],
                    "type": "function",
                    "function": {"name": r["tool_name"], "arguments": r["arguments"]},
                }
                if batch is None or r["group_id"] != batch:
                    messages.extend(outputs)
                    outputs = []
                    filler = None
                    last = messages[-1].get("content") or ""
                    if messages[-1]["role"] == "assistant" and last.startswith(
                        _TOOL_FILLERS.get(r["tool_name"], ())
                    ):
                        filler = messages.pop()
                    messages.append({"role": "assistant", "content": None})
                    if filler:
                        outputs.append(filler)
                messages[-1].setdefault("tool_calls", []).append(call)
                batch = r["group_id"]
                continue
            role = {"user_msg": "user", "assistant_msg": "assistant"}.get(r["type"])
            if role is None or not r["content"]:
                continue
            messages.extend(outputs)
            outputs = []
            batch = None
            messages.append({"role": role, "content": r["content"]})
        messages.extend(outputs)
        return messages

    def turns(self, *, limit: int | None = None) -> list[ReplayTurn]:
        """Load every user turn with its full per-turn context.

        Joins policy_log to user turns by ordinal index when available
        (pre-0.31.0 sessions). For post-0.31.0 sessions (CHANGELOG:
        `policy_log` frozen 2026-06-01), no rows exist — walks the user
        turns directly from `turns`, synthesises a default `ResponsePolicy`
        per turn, and derives `topic_content_id` from the most recent
        preceding `fetch_subscription_item` / `fetch_user_content` tool
        call (mirrors production's `set_active_content_id` write path).

        The Topic Card is freshly fetched per turn from corpus.db so
        replays always see the card as it stands today (acceptable in
        practice — Topic Cards rarely move, and historic-card replay
        would need its own snapshot machinery).
        """
        meta = self.metadata()
        profile_card = self.profile_card_at(meta.started_at)

        all_turns = [
            {"id": t.id, "role": t.role, "content": t.content}
            for t in session_store.get_session_turns(
                self.session_id, db_path=self.sessions_db_path
            )
            if t.content is not None
        ]
        with sqlite3.connect(self.sessions_db_path) as con:
            con.row_factory = sqlite3.Row
            policy_rows = con.execute(
                "SELECT turn_index, intent, opening_angle, hook_anchor, "
                "       next_move_type, topic_content_id, topic_prompt_label "
                "FROM policy_log WHERE session_id = ? ORDER BY turn_index ASC",
                (self.session_id,),
            ).fetchall()

        user_indices = [i for i, t in enumerate(all_turns) if t["role"] == "user"]
        if limit is not None:
            user_indices = user_indices[:limit]

        has_policy_log = bool(policy_rows)
        out: list[ReplayTurn] = []
        for ord_i, ti in enumerate(user_indices):
            t = all_turns[ti]
            if not t["content"] or not t["content"].strip():
                continue

            recorded = _join_assistant_responses(all_turns, ti, user_indices, ord_i)

            if has_policy_log and ord_i < len(policy_rows):
                # Pre-0.31.0 path: policy_log + topic_prompt_label live.
                p = policy_rows[ord_i]
                topic_content_id = p["topic_content_id"]
                policy = ResponsePolicy(
                    opening_angle=p["opening_angle"] or "explain",
                    hook_anchor=p["hook_anchor"] or "",
                    next_move_type=p["next_move_type"] or "paraphrase_check",
                    topic_content_id=topic_content_id,
                )
                topic_prompt_label = p["topic_prompt_label"]
                intent: str | None = p["intent"]
            else:
                # Post-0.31.0 path: no policy_log row. Derive active
                # content_id by scanning backward from this user turn
                # for the most recent fetch tool_call; synthesise a
                # neutral default policy (matches production behaviour
                # — no intent classifier fires either).
                topic_content_id = _derive_active_content_id(all_turns, ti)
                policy = ResponsePolicy(
                    opening_angle="explain",
                    hook_anchor="",
                    next_move_type="paraphrase_check",
                    topic_content_id=topic_content_id,
                )
                topic_prompt_label = None
                intent = None

            topic_card: dict[str, str | list[str]] = (
                get_topic_card(topic_content_id, db_path=self.corpus_db_path)
                if topic_content_id
                else {}
            )

            out.append(
                ReplayTurn(
                    id=f"turn_{t['id']}",
                    ordinal=ord_i,
                    user_text=t["content"].strip(),
                    topic_content_id=topic_content_id,
                    topic_prompt_label=topic_prompt_label,
                    topic_card=topic_card,
                    profile_card=profile_card,
                    policy=policy,
                    intent=intent,
                    recorded_response=recorded,
                )
            )
        return out


import json as _json
import re as _re

# What each tool says through `session.say()` while it runs
# (services/agent/src/agent/tools/). `events` logs that line before the call,
# which is only recorded once the tool finishes; production's context holds the
# call first. Pinned against the tool source by test_replay_production_messages.
_TOOL_FILLERS: dict[str, tuple[str, ...]] = {
    "fetch_subscription": ("Fetching from ",),
    "fetch_subscription_item": ("Fetching the content now.",),
    "fetch_user_content": ("Fetching the ", "Transcribing the podcast now."),
    "ask_about_content": ("Let me look that up in the content.",),
    "recall": ("Let me check what you've read on this.",),
}

# Tool calls that set `_ACTIVE_CONTENT_ID_BY_SESSION` in production
# (`services/agent/src/agent/tools/_common.py:set_active_content_id`).
# Replay mirrors that write path when policy_log is unavailable so the
# Topic Card injection still fires on post-0.31.0 sessions.
_FETCH_TOOLS_WITH_CONTENT_ID = ("fetch_subscription_item", "fetch_user_content")
_CONTENT_ID_ARG_RE = _re.compile(r'"content_id"\s*:\s*"([^"]+)"')


def _derive_active_content_id(
    all_turns: list[dict],
    user_ti: int,
) -> str | None:
    """Scan backward from the user turn at `user_ti` for the most recent
    fetch tool_call's content_id. Returns None when no preceding fetch
    has been observed yet (e.g. session opener before any drilldown).

    The tool_call row's `content` column stores the args JSON inline
    (see `agent.py:on_tools_executed` writing `f"{call.name}({call.arguments}..."`).
    Cheapest robust extraction: regex on `"content_id":"..."`. Falls back
    to a full `json.loads` of the parenthesised args when the regex
    misses (defensive — shouldn't happen on production-shape rows).
    """
    for i in range(user_ti - 1, -1, -1):
        row = all_turns[i]
        if row["role"] != "tool_call":
            continue
        content = row["content"] or ""
        if not any(tool in content for tool in _FETCH_TOOLS_WITH_CONTENT_ID):
            continue
        match = _CONTENT_ID_ARG_RE.search(content)
        if match:
            return match.group(1)
        # Fallback — parse JSON inside the `tool_name(<json>)` form.
        open_paren = content.find("(")
        close_paren = content.rfind(")")
        if open_paren != -1 and close_paren > open_paren:
            try:
                args = _json.loads(content[open_paren + 1 : close_paren])
                if isinstance(args, dict) and isinstance(args.get("content_id"), str):
                    return args["content_id"]
            except _json.JSONDecodeError:
                pass
    return None


def _join_assistant_responses(
    all_turns: list[dict],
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
