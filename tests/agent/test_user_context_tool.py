"""The `get_user_context` tool: answers from the `context_pages` store, never
from Notion, and names the user's pages in a description built per session.
"""

import re

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

KOS_BODY = "Voice agent plus pipeline. Recall has five lanes."
LIST = "The user's most recently edited projects, as name (aliases), separated by ';': "


@pytest.fixture
def db(tmp_path, monkeypatch) -> Path:
    from core.config import Settings, settings
    from knowledge import user_store

    # Fail on a missing field before touching `settings`: a failed setattr on
    # a pydantic Settings prints its repr, which carries live API keys.
    for field in ("notion_lookup_token", "notion_context_data_source_id"):
        assert field in Settings.model_fields
    path = tmp_path / "user_model.db"
    monkeypatch.setattr(user_store, "DB_PATH", path)
    monkeypatch.setattr(settings, "notion_lookup_token", "secret_test")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "ctx-ds")
    return path


def _page(
    db: Path,
    page_id: str,
    name: str,
    aliases: str = "",
    body: str = "",
    *,
    edited: str = "2026-10-01T09:00:00.000Z",
    truncated: bool = False,
) -> None:
    from knowledge.user_store import upsert_context_page

    upsert_context_page(
        page_id,
        name=name,
        aliases=aliases,
        body_md=body or f"Body of {name}.",
        truncated=truncated,
        notion_edited_at=edited,
        db_path=db,
    )


def _ctx():
    ctx = MagicMock()
    ctx.session = MagicMock()
    return ctx


async def _ask(query=None) -> str:
    from agent.tools import user_context

    tool = user_context.build_get_user_context_tool()
    if query is None:
        return await tool._func(_ctx())
    return await tool._func(_ctx(), query=query)


def _description() -> str:
    from agent.tools import user_context

    return user_context.build_get_user_context_tool().info.description


# ── answers ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("query", ["kos", "K O S", "Knowledge OS", "knowledge-os"])
async def test_a_name_or_alias_returns_the_current_edition(db, query) -> None:
    _page(db, "p1", "Knowledge OS", "kos, knowledge os", KOS_BODY)
    _page(db, "p2", "Pricing pipeline")

    out = await _ask(query)

    assert KOS_BODY in out
    assert "Knowledge OS" in out
    assert "Body of Pricing pipeline" not in out


async def test_the_tool_never_calls_notion(db) -> None:
    from agent.tools import user_context

    _page(db, "p1", "Knowledge OS", "kos", KOS_BODY)
    with patch.object(user_context, "NotionClient") as built:
        await _ask("kos")
    built.assert_not_called()


async def test_a_unique_partial_name_matches(db) -> None:
    _page(db, "p1", "Knowledge OS", "", KOS_BODY)
    _page(db, "p2", "Pricing pipeline")
    assert KOS_BODY in await _ask("knowledge")


async def test_an_exact_match_beats_a_longer_name_containing_it(db) -> None:
    _page(db, "p1", "Knowledge OS", "", KOS_BODY)
    _page(db, "p2", "Knowledge OS Archive", "", "Old notes.")
    assert KOS_BODY in await _ask("Knowledge OS")


async def test_a_query_containing_a_name_matches_it(db) -> None:
    _page(db, "p1", "Knowledge OS", "kos", KOS_BODY)
    _page(db, "p2", "Pricing pipeline")
    assert KOS_BODY in await _ask("my kos project")


async def test_an_ambiguous_query_lists_titles_and_asks(db) -> None:
    _page(db, "p1", "Knowledge OS", "os")
    _page(db, "p2", "Pricing OS", "os")

    out = await _ask("os")

    assert "Knowledge OS" in out and "Pricing OS" in out
    assert "Body of" not in out
    assert "Ask which one" in out


async def test_no_match_names_the_query_lists_titles_and_says_to_ask(db) -> None:
    _page(db, "p1", "Knowledge OS", "kos")
    _page(db, "p2", "Pricing pipeline")

    out = await _ask("knowledge or rest")

    assert '"knowledge or rest"' in out
    assert "Knowledge OS" in out and "Pricing pipeline" in out
    assert "Body of" not in out
    assert "Ask the user which one they meant" in out


async def test_no_query_lists_every_name_newest_first_without_bodies(db) -> None:
    for i in range(30):
        _page(
            db,
            f"p{i}",
            f"Project {i:02d}",
            f"p{i}",
            edited=f"2026-09-{i + 1:02d}T09:00:00.000Z",
        )

    out = await _ask()

    assert "Body of" not in out
    for i in range(30):
        assert f"Project {i:02d} (p{i})" in out
    positions = [out.index(f"Project {i:02d} (") for i in range(29, -1, -1)]
    assert positions == sorted(positions)


async def test_a_long_page_is_cut_with_a_continuation_marker(db) -> None:
    long_body = "\n".join(
        f"Line {i} of a long page about recall lanes." for i in range(600)
    )
    _page(db, "p1", "Knowledge OS", "kos", long_body)

    out = await _ask("kos")

    assert len(out) <= 12_000
    shown = out.split("---\n", 1)[1].split("\n[page continues:")[0]
    omitted = int(
        re.search(r"\[page continues: (\d+) more characters not shown\]", out)[1]
    )
    assert long_body.startswith(shown)
    assert long_body[len(shown)] == "\n"  # cut at a line break
    assert omitted == len(long_body) - len(shown)


async def test_a_page_notion_truncated_says_so(db) -> None:
    _page(db, "p1", "Knowledge OS", "kos", KOS_BODY, truncated=True)
    out = await _ask("kos")
    assert KOS_BODY in out
    assert "page continues" in out


async def test_a_closed_page_is_not_served(db) -> None:
    from knowledge.user_store import close_context_pages_except

    _page(db, "p1", "Knowledge OS", "kos", KOS_BODY)
    _page(db, "p2", "Pricing pipeline")
    close_context_pages_except({"p2"}, db_path=db)

    out = await _ask("kos")

    assert KOS_BODY not in out
    assert "Pricing pipeline" in out


async def test_not_configured_says_so(db, monkeypatch) -> None:
    from core.config import settings

    monkeypatch.setattr(settings, "notion_context_data_source_id", "")
    assert await _ask("kos") == "User context is not configured."


# ── description ─────────────────────────────────────────────────────────────


def test_the_description_names_each_page_with_its_aliases_and_no_body(db) -> None:
    _page(db, "p1", "Knowledge OS", "kos, knowledge os", KOS_BODY)
    _page(db, "p2", "Pricing pipeline", edited="2026-09-01T09:00:00.000Z")

    description = _description()

    assert "Knowledge OS (kos, knowledge os)" in description
    assert "Pricing pipeline" in description
    assert "five lanes" not in description
    assert description.endswith(
        f"{LIST}Knowledge OS (kos, knowledge os); Pricing pipeline."
    )
    assert (
        "If the user asks what you know about their projects, say what the project pages hold."
        in (" ".join(description.split()))
    )


def test_the_description_says_project_page_never_note(db) -> None:
    """save_note and save_brief own the word "note"; reusing it for the user's
    Notion pages made "save that as a note" read as ambiguous (8 of 10 runs asked
    "a note, or a brief?" against 1 of 10 without this tool)."""
    import re

    _page(db, "p1", "Knowledge OS", "kos")

    description = _description()

    assert "project page" in description
    assert not re.search(r"\bnotes?\b", description, re.IGNORECASE)


def test_a_closed_page_leaves_the_description(db) -> None:
    from knowledge.user_store import close_context_pages_except

    _page(db, "p1", "Knowledge OS", "kos")
    _page(db, "p2", "Pricing pipeline")
    close_context_pages_except({"p1"}, db_path=db)

    assert "Pricing pipeline" not in _description()


def test_with_no_pages_the_description_is_the_static_text(db) -> None:
    from agent.tools import user_context

    assert _description() == user_context.get_user_context.info.description
    assert "most recently edited projects" not in _description()


def test_not_configured_the_description_is_the_static_text(db, monkeypatch) -> None:
    from agent.tools import user_context
    from core.config import settings

    _page(db, "p1", "Knowledge OS", "kos")
    monkeypatch.setattr(settings, "notion_lookup_token", "")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "")

    assert _description() == user_context.get_user_context.info.description


def test_the_name_list_is_capped_at_ten_newest_and_four_hundred_chars(db) -> None:
    for i in range(30):
        _page(
            db,
            f"p{i}",
            f"Project {i:02d}",
            f"alias {i}",
            edited=f"2026-09-{i + 1:02d}T09:00:00.000Z",
        )

    description = _description()
    names = description[description.index(LIST) :]

    assert "Project 29" in names and "Project 20" in names
    assert "Project 19" not in names
    listed = names.split("; and ")[0]
    assert len(listed) <= 400 + len(LIST)
    assert "and 20 more; call with an empty query to list them all" in names


def test_long_aliases_hit_the_char_cap_before_the_name_cap(db) -> None:
    long_aliases = ", ".join(f"spoken form {j}" for j in range(12))
    for i in range(5):
        _page(
            db,
            f"p{i}",
            f"Project {i}",
            long_aliases,
            edited=f"2026-09-{i + 1:02d}T09:00:00.000Z",
        )

    names = _description()
    names = names[names.index(LIST) :]

    assert "more; call with an empty query to list them all" in names
    listed = names.split("; and ")[0].removeprefix(LIST)
    assert len(listed) <= 400
    entries = listed.split("; ")
    assert entries[0] == f"Project 4 ({long_aliases})"  # newest first
    assert all(e.endswith(f"({long_aliases})") for e in entries)  # whole entries


async def test_a_partial_match_needs_whole_words(db) -> None:
    _page(db, "p1", "Knowledge OS", "kos", KOS_BODY)
    assert "No project page" in await _ask("Kostco")
    assert KOS_BODY in await _ask("my kos project")
    assert KOS_BODY in await _ask("knowledge")


def test_a_first_entry_over_the_cap_lists_no_names(db) -> None:
    long_aliases = ", ".join(f"spoken form number {j}" for j in range(30))
    assert len(long_aliases) > 400
    _page(db, "p1", "Only project", long_aliases)

    description = _description()

    assert description.endswith(
        "The user has 1 project(s); call with an empty query to list them."
    )
    assert "Only project" not in description


async def test_a_huge_truncated_page_still_fits_the_reply_cap(db) -> None:
    body = "x" * 1_100_000
    _page(db, "p1", "Knowledge OS", "kos", body, truncated=True)

    out = await _ask("kos")

    assert len(out) <= 12_000
    shown = out.split("---\n", 1)[1].split("\n[page continues:")[0]
    omitted = int(
        re.search(r"\[page continues: (\d+) more characters not shown\]", out)[1]
    )
    assert omitted == len(body) - len(shown)


async def test_a_page_whose_name_fills_the_cap_is_still_cut_to_it(db) -> None:
    name = "N" * 12_500
    _page(db, "p1", name, "", "y" * 50_000)

    out = await _ask(name)

    assert len(out) <= 12_000
