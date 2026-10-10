"""Session-start resume: the greeting, the per-session pin, and the tool.

The pin is the piece the session-start greeting offered. `resume_last_piece`
reopens it, and either fetch path runs the `[resume]` block in resume mode
only for that piece.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from agent.tools import _common


def _row(content_id: str, source_key: str, *, author: str | None = "Priya Rao"):
    row = MagicMock()
    row.content_id = content_id
    row.source_key = source_key
    row.url = "https://example.com/why-rag-evals-lie"
    row.title = "Why RAG evals lie"
    row.author = author
    return row


def _context() -> MagicMock:
    ctx = MagicMock()
    ctx.session = MagicMock()
    ctx.speech_handle = MagicMock()
    return ctx


# --- greeting ---------------------------------------------------------------


@pytest.mark.parametrize(
    "hour,author,expected",
    [
        (
            8,
            "Priya Rao",
            "Good morning. Last time was Why RAG evals lie by Priya Rao, want to pick that back up?",
        ),
        (
            14,
            "Priya Rao",
            "Good afternoon. Last time was Why RAG evals lie by Priya Rao, want to pick that back up?",
        ),
        (
            20,
            "Priya Rao",
            "Good evening. Last time was Why RAG evals lie by Priya Rao, want to pick that back up?",
        ),
        (
            20,
            None,
            "Good evening. Last time was Why RAG evals lie, want to pick that back up?",
        ),
        (
            20,
            "",
            "Good evening. Last time was Why RAG evals lie, want to pick that back up?",
        ),
    ],
)
def test_greeting_text(hour, author, expected):
    from agent.memory.context import resume_greeting

    assert resume_greeting("Why RAG evals lie", author, hour) == expected


# --- pin --------------------------------------------------------------------


def test_pin_is_set_and_row_returned_when_the_piece_resolves(monkeypatch):
    row = _row("kp_queue::rao", "kp_queue")
    monkeypatch.setattr(
        _common.session_store,
        "get_resume_target",
        lambda sid, **k: ("kp_queue::rao", "prev"),
    )
    with patch("knowledge.store.get_content_by_id", return_value=row) as lookup:
        got = _common.pin_resume_target("sess-pin-1")
    lookup.assert_called_once_with("kp_queue::rao")
    assert got is row
    assert _common.get_resume_pin("sess-pin-1") == "kp_queue::rao"


def test_no_pin_when_corpus_cannot_resolve_the_piece(monkeypatch):
    monkeypatch.setattr(
        _common.session_store,
        "get_resume_target",
        lambda sid, **k: ("kp_queue::gone", "prev"),
    )
    with patch("knowledge.store.get_content_by_id", return_value=None):
        assert _common.pin_resume_target("sess-pin-2") is None
    assert _common.get_resume_pin("sess-pin-2") is None


def test_no_pin_when_previous_session_opened_nothing(monkeypatch):
    monkeypatch.setattr(
        _common.session_store, "get_resume_target", lambda sid, **k: None
    )
    assert _common.pin_resume_target("sess-pin-3") is None
    assert _common.get_resume_pin("sess-pin-3") is None


# --- tool -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tool_without_pin_says_nothing_to_resume(monkeypatch):
    from agent import tracing
    from agent.tools import content

    monkeypatch.setattr(tracing, "_session_id", "sess-tool-0", raising=False)
    with (
        patch.object(
            content, "_fetch_via_subscription_handler", new=AsyncMock()
        ) as sub,
        patch.object(content.store, "get_content_by_id") as lookup,
        patch.object(content, "fetch_user_content") as user_path,
        patch.object(_common.session_store, "get_resume_target") as resolver,
    ):
        out = await content.resume_last_piece._func(_context())
    assert "nothing to resume" in out.lower()
    user_path._func.assert_not_called()
    resolver.assert_not_called()
    sub.assert_not_awaited()
    lookup.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cid,source", [("kp_queue::rao", "kp_queue"), ("medium::https://x", "medium")]
)
async def test_tool_reopens_a_configured_subscription_piece_through_its_handler(
    monkeypatch, cid, source
):
    from agent import tracing
    from agent.tools import content

    row = _row(cid, source)
    monkeypatch.setattr(tracing, "_session_id", "sess-tool-1", raising=False)
    monkeypatch.setitem(_common._RESUME_PIN_BY_SESSION, "sess-tool-1", row.content_id)
    ctx = _context()
    with (
        patch.dict(
            "agent.tools.content.subscriptions.SUBSCRIPTIONS",
            {source: {"type": source, "type_attrs": {}}},
            clear=True,
        ),
        patch.object(content.store, "get_content_by_id", return_value=row) as lookup,
        patch.object(
            content,
            "_fetch_via_subscription_handler",
            new=AsyncMock(return_value="reopened narrative"),
        ) as sub,
    ):
        out = await content.resume_last_piece._func(ctx)
    lookup.assert_called_once_with(cid)
    sub.assert_awaited_once_with(ctx, row)
    assert out == "reopened narrative"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cid,source",
    [
        ("article::https://example.com/why-rag-evals-lie", "article"),
        ("kp_queue::unconfigured", "kp_queue"),
    ],
)
async def test_tool_reopens_an_unconfigured_source_through_the_user_content_path(
    monkeypatch, cid, source
):
    from agent import tracing
    from agent.tools import content

    row = _row(cid, source)
    monkeypatch.setattr(tracing, "_session_id", "sess-tool-2", raising=False)
    monkeypatch.setitem(_common._RESUME_PIN_BY_SESSION, "sess-tool-2", row.content_id)
    ctx = _context()
    user_path = MagicMock()
    user_path._func = AsyncMock(return_value="reopened via url")
    with (
        patch.dict("agent.tools.content.subscriptions.SUBSCRIPTIONS", {}, clear=True),
        patch.object(content.store, "get_content_by_id", return_value=row),
        patch.object(content, "fetch_user_content", new=user_path),
        patch.object(
            content, "_fetch_via_subscription_handler", new=AsyncMock()
        ) as sub,
    ):
        out = await content.resume_last_piece._func(ctx)
    assert out == "reopened via url"
    user_path._func.assert_awaited_once_with(ctx, url=row.url)
    sub.assert_not_awaited()


def test_tool_is_registered_in_production():
    import inspect

    from agent.agent import _ALL_TOOLS
    from agent.tools.content import resume_last_piece

    assert any(t is resume_last_piece for t in _ALL_TOOLS)
    # The model gets no argument to fill: the pin, not the model, names the piece.
    assert list(inspect.signature(resume_last_piece._func).parameters) == ["context"]


# --- resume mode at both fetch paths ----------------------------------------


def _one_prior_turn(monkeypatch):
    monkeypatch.setattr(
        _common.session_store,
        "get_prior_discussion",
        lambda cid, sid, **k: [("assistant", "beat one")],
    )


@pytest.mark.parametrize(
    "pinned_in,cid,resume",
    [
        ("this", "kp_queue::rao", True),
        ("this", "kp_queue::other", False),
        ("another", "kp_queue::rao", False),  # a pin never leaks across sessions
    ],
)
def test_precomputed_path_uses_resume_mode_only_for_the_pinned_piece(
    monkeypatch, pinned_in, cid, resume
):
    from agent import tracing

    _one_prior_turn(monkeypatch)
    monkeypatch.setattr(tracing, "_session_id", "sess-mode-1", raising=False)
    owner = "sess-mode-1" if pinned_in == "this" else "sess-mode-elsewhere"
    monkeypatch.setitem(_common._RESUME_PIN_BY_SESSION, owner, "kp_queue::rao")
    out = _common.open_precomputed_extraction(cid, "Delivery beats (3):\n1. a")
    assert ("at most two" in out) is resume
    assert "beat one" in out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "pinned_in,cid,resume",
    [
        ("this", "kp_queue::rao", True),
        ("this", "kp_queue::other", False),
        ("another", "kp_queue::rao", False),  # a pin never leaks across sessions
    ],
)
async def test_extract_path_uses_resume_mode_only_for_the_pinned_piece(
    monkeypatch, pinned_in, cid, resume
):
    from agent import tracing

    _one_prior_turn(monkeypatch)
    monkeypatch.setattr(tracing, "_session_id", "sess-mode-2", raising=False)
    owner = "sess-mode-2" if pinned_in == "this" else "sess-mode-elsewhere"
    monkeypatch.setitem(_common._RESUME_PIN_BY_SESSION, owner, "kp_queue::rao")
    # Short content skips the extraction service but still carries the offer.
    out = await _common.extract_content("short body", cid, caller="test")
    assert ("at most two" in out) is resume
    assert "beat one" in out


@pytest.mark.parametrize("title", [None, ""])
def test_no_pin_when_the_piece_has_no_title(monkeypatch, title):
    row = _row("kp_queue::untitled", "kp_queue")
    row.title = title
    monkeypatch.setattr(
        _common.session_store,
        "get_resume_target",
        lambda sid, **k: ("kp_queue::untitled", "prev"),
    )
    with patch("knowledge.store.get_content_by_id", return_value=row):
        assert _common.pin_resume_target("sess-pin-4") is None
    assert _common.get_resume_pin("sess-pin-4") is None


# --- session start ------------------------------------------------------------


def _agent_session() -> MagicMock:
    s = MagicMock()
    s.say = AsyncMock()
    s.generate_reply = AsyncMock()
    return s


@pytest.mark.asyncio
async def test_new_session_with_a_target_speaks_the_template_not_the_llm(monkeypatch):
    from agent import agent as agent_mod
    from agent.memory.context import resume_greeting

    row = _row("kp_queue::rao", "kp_queue")
    monkeypatch.setattr(agent_mod, "pin_resume_target", lambda sid: row)
    s = _agent_session()
    await agent_mod._greet(s, "sess-g1", is_rejoin=False, hour=20)
    s.say.assert_awaited_once_with(resume_greeting(row.title, row.author, 20))
    s.generate_reply.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "summary,phrase",
    [("a summary", "what they'd like to look at"), (None, "which newsletter")],
)
async def test_new_session_without_a_target_keeps_todays_greeting(
    monkeypatch, summary, phrase
):
    from agent import agent as agent_mod

    monkeypatch.setattr(agent_mod, "pin_resume_target", lambda sid: None)
    monkeypatch.setattr(
        agent_mod.session_store, "get_last_session_summary", lambda: summary
    )
    s = _agent_session()
    await agent_mod._greet(s, "sess-g2", is_rejoin=False, hour=20)
    s.say.assert_not_awaited()
    s.generate_reply.assert_awaited_once()
    assert phrase in s.generate_reply.await_args.kwargs["instructions"]


@pytest.mark.asyncio
async def test_rejoin_re_pins_without_repeating_the_offer(monkeypatch):
    from agent import agent as agent_mod

    pinned: list[str] = []
    monkeypatch.setattr(
        agent_mod,
        "pin_resume_target",
        lambda sid: pinned.append(sid) or _row("x", "kp_queue"),
    )
    s = _agent_session()
    await agent_mod._greet(s, "sess-g3", is_rejoin=True, hour=20)
    assert pinned == ["sess-g3"]
    s.say.assert_not_awaited()
    s.generate_reply.assert_awaited_once()
    assert "reconnected" in s.generate_reply.await_args.kwargs["instructions"]


@pytest.mark.asyncio
@pytest.mark.parametrize("raising", ["resolver", "corpus"])
async def test_a_failing_resume_lookup_falls_back_to_todays_greeting(
    monkeypatch, raising
):
    from agent import agent as agent_mod

    def boom(*a, **k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(
        _common.session_store,
        "get_resume_target",
        boom if raising == "resolver" else (lambda sid, **k: ("kp_queue::rao", "p")),
    )
    monkeypatch.setattr(
        agent_mod.session_store, "get_last_session_summary", lambda: None
    )
    s = _agent_session()
    with patch("knowledge.store.get_content_by_id", side_effect=boom):
        await agent_mod._greet(s, "sess-g4", is_rejoin=False, hour=20)
    s.say.assert_not_awaited()
    s.generate_reply.assert_awaited_once()
    assert _common.get_resume_pin("sess-g4") is None
