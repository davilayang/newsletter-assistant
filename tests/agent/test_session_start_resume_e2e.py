"""End-to-end: a piece left half-delivered in one session is offered and
reopened at the start of the next.

Runs the real sessions.db code against a temp file seeded the way the agent
writes it, then the real pin, greeting and tool. Only corpus lookup and
knowledge-pipeline's queue read are stubbed. The previous session spends 14
messages on the piece and delivers its first beats in the opening four, which
is what the 6-message tail used to drop: 68 of 190 pieces opened in production
from 2026-07-01 ran past 6 messages.
"""

import json
import sqlite3

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from knowledge import session_store as ss

CID = "kp_queue::3e2d130d-6131-8058-ad28-ca1028d544d6"
FIRST_BEAT = "Priya Rao says leaderboard RAG scores leak the test set into retrieval."
NARRATIVE = (
    "Core idea: RAG evaluations overstate quality because of leakage.\n\n"
    "Delivery beats (6):\n1. Leak test\n2. Retrieval overlap\n3. Judge bias\n"
    "4. Held-out-set fix\n5. Cost numbers\n6. What to measure instead"
)


def _seed(db: Path) -> None:
    def start(sid: str, day: int) -> None:
        ss.create_session(sid, db_path=db)
        with sqlite3.connect(db) as conn:
            conn.execute(
                "UPDATE sessions SET started_at = ? WHERE session_id = ?",
                (f"2026-10-{day:02d}T20:00:00+00:00", sid),
            )

    start("prev", 8)
    ss.record_message("prev", "assistant", "Evening, what shall we read?", db_path=db)
    ss.record_message("prev", "user", "open the RAG evals piece", db_path=db)
    ss.record_tool_call(
        "prev",
        tool_name="fetch_subscription_item",
        arguments=json.dumps({"content_id": CID}),
        result=f"[content_id: {CID}]\n\n{NARRATIVE}",
        db_path=db,
    )
    with sqlite3.connect(db) as conn:  # the recorder stamps the wall clock
        conn.execute("UPDATE tool_calls SET timestamp = '2026-10-08T20:01:00+00:00'")
    talk = [FIRST_BEAT, "how did she test that?", "beat two", "go on", "beat three"]
    talk += [f"follow-up {i}" for i in range(9)]
    for i, text in enumerate(talk):
        ss.record_message(
            "prev", "assistant" if i % 2 == 0 else "user", text, db_path=db
        )
    start("current", 9)


def _row() -> MagicMock:
    row = MagicMock()
    row.content_id = CID
    row.source_key = "kp_queue"
    row.url = "https://example.com/why-rag-evals-lie"
    row.title = "Why RAG evals lie"
    row.author = "Priya Rao"
    row.content_md = "previously fetched body"
    return row


@pytest.mark.asyncio
async def test_half_delivered_piece_is_offered_and_reopened(tmp_path, monkeypatch):
    from agent import agent as agent_mod
    from agent import tracing
    from agent.tools import _common, content
    from core.extraction.schemas import Followups
    from knowledge.fetcher.kp_queue import KpExtractionArtifacts

    db = tmp_path / "sessions.db"
    _seed(db)
    monkeypatch.setattr(ss, "DB_PATH", db)
    monkeypatch.setattr(tracing, "_session_id", "current", raising=False)
    row = _row()

    assert ss.get_resume_target("current") == (CID, "prev")

    with patch("knowledge.store.get_content_by_id", return_value=row):
        pinned = _common.pin_resume_target("current")
    assert pinned is row

    session = MagicMock()
    session.generate_reply = AsyncMock()
    with patch.object(agent_mod, "pin_resume_target", return_value=pinned):
        await agent_mod._greet(session, "current", is_rejoin=False)
    offer = session.generate_reply.await_args.kwargs["instructions"]
    assert "Why RAG evals lie" in offer and "Priya Rao" in offer

    ctx = MagicMock()
    with (
        patch.object(content.store, "get_content_by_id", return_value=row),
        patch.object(content.store, "touch_content"),
        patch.dict(
            "agent.tools.content.subscriptions.SUBSCRIPTIONS",
            {
                "kp_queue": {
                    "label": "Knowledge Queue",
                    "type": "kp_queue",
                    "type_attrs": {},
                    "speech_aliases": ["kp queue"],
                }
            },
        ),
        patch(
            "agent.subscriptions._handlers.load_kp_extraction_artifacts_by_page_id",
            return_value=KpExtractionArtifacts(
                narrative_md=NARRATIVE,
                topic_card=None,
                followups=Followups(questions=["a?", "b?", "c?", "d?"]),
            ),
        ),
        patch("agent.subscriptions._handlers.mark_consumed"),
        patch("agent.tools.content.spawn_publish_followups"),
    ):
        out = await content.resume_last_piece._func(ctx)

    assert NARRATIVE in out
    resume_block = out[out.index("[resume]") : out.index(f"[content_id: {CID}]")]
    assert FIRST_BEAT in resume_block  # message 1 of 14: the 6-message tail dropped it
    assert "follow-up 8" in resume_block  # message 14 of 14
    assert "at most two" in out  # resume mode, because this piece is pinned
    assert "mid-conversation" not in out
