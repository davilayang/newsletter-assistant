"""End-to-end: context pages edited in Notion reach the agent from the DB.

Runs the real session-start sync, the real user_model.db store (temp file) and
the real `get_user_context` tool. Only the Notion SDK client is faked, and the
fake answers with the scrubbed real responses captured from the "Agent context"
database (tests/agent/fixtures/notion_user_context/), with titles, aliases and
bodies replaced by invented text.

The path it walks: a sync writes the current editions; the user names a project
in a spoken garble ("K O S") and gets its page; a one-word edit in Notion makes a
second version on the next sync and the tool returns it; an unchanged sync
fetches no markdown and writes nothing; unchecking Is Active drops a page from the
tool and from the per-session name list; a Notion outage leaves the last good
edition readable.
"""

import copy
import json
import sqlite3

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "notion_user_context"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


class FakeNotion:
    """Answers `data_sources.query` and `pages.retrieve_markdown` from the
    scrubbed fixtures; `rows` and `bodies` are edited by the test to play
    the user editing Notion between sessions."""

    def __init__(self) -> None:
        query = _load("query")
        self.row_template = copy.deepcopy(query["results"][0])
        self.markdown_template = _load("markdown")
        self.query_template = query
        self.rows: list[dict] = []
        self.bodies: dict[str, str] = {}
        self.markdown_calls: list[str] = []
        self.query_calls: list[dict] = []
        self.fail = False
        self.fail_markdown: set[str] = set()
        self.fail_from_page: int | None = None
        self.truncated: set[str] = set()
        self.page_size = 100
        self.data_sources = MagicMock()
        self.data_sources.query.side_effect = self._query
        self.pages = MagicMock()
        self.pages.retrieve_markdown.side_effect = self._markdown

    def add(self, page_id, *, name, aliases, body, edited, active=True):
        row = copy.deepcopy(self.row_template)
        row["id"] = page_id
        props = row["properties"]
        props["Name"]["title"] = [{**props["Name"]["title"][0], "plain_text": name}]
        props["Aliases"]["rich_text"] = (
            [{**props["Aliases"]["rich_text"][0], "plain_text": aliases}]
            if aliases
            else []
        )
        props["Is Active"]["checkbox"] = active
        props["Name"]["title"][0]["text"] = {"content": name, "link": None}
        if aliases:
            props["Aliases"]["rich_text"][0]["text"] = {
                "content": aliases,
                "link": None,
            }
        row["last_edited_time"] = edited
        self.rows.append(row)
        self.bodies[page_id] = body

    def row(self, page_id: str) -> dict:
        return next(r for r in self.rows if r["id"] == page_id)

    def _query(self, **kwargs):
        self.query_calls.append(kwargs)
        if self.fail:
            raise RuntimeError("Notion unavailable")
        start = int(kwargs.get("start_cursor") or 0)
        if (
            self.fail_from_page is not None
            and start >= self.fail_from_page * self.page_size
        ):
            raise RuntimeError("Notion unavailable mid-listing")
        end = start + self.page_size
        out = copy.deepcopy(self.query_template)
        out["results"] = copy.deepcopy(self.rows[start:end])
        out["has_more"] = end < len(self.rows)
        out["next_cursor"] = str(end) if out["has_more"] else None
        return out

    def _markdown(self, page_id: str, **_kwargs):
        self.markdown_calls.append(page_id)
        if page_id in self.fail_markdown:
            raise RuntimeError("markdown export failed")
        out = copy.deepcopy(self.markdown_template)
        out["markdown"] = self.bodies[page_id]
        out["truncated"] = page_id in self.truncated
        return out


def _ctx():
    ctx = MagicMock()
    ctx.session = MagicMock()
    return ctx


def _versions(db: Path, page_id: str) -> list[tuple]:
    with sqlite3.connect(db) as conn:
        return conn.execute(
            "SELECT body_md, valid_to FROM context_pages"
            " WHERE notion_page_id = ? ORDER BY id",
            (page_id,),
        ).fetchall()


@pytest.fixture
def env(tmp_path, monkeypatch):
    from core.config import Settings, settings
    from knowledge import user_store

    # Fail on the missing field before touching `settings`: a failed setattr
    # on a pydantic Settings prints its repr, which carries live API keys.
    assert "notion_context_data_source_id" in Settings.model_fields
    assert "notion_lookup_token" in Settings.model_fields
    db = tmp_path / "user_model.db"
    monkeypatch.setattr(user_store, "DB_PATH", db)
    monkeypatch.setattr(settings, "notion_lookup_token", "secret_test")
    monkeypatch.setattr(settings, "notion_context_data_source_id", "ctx-ds")
    fake = FakeNotion()
    fake.add(
        "page-kos",
        name="Knowledge OS",
        aliases="kos, knowledge os",
        body="Voice agent plus pipeline. Recall has five lanes.",
        edited="2026-10-01T09:00:00.000Z",
    )
    fake.add(
        "page-pricing",
        name="Pricing pipeline",
        aliases="",
        body="Batch pricing jobs on Airflow.",
        edited="2026-10-01T09:00:00.000Z",
    )
    from agent.tools import user_context

    monkeypatch.setattr(user_context, "_notion_client", None, raising=False)
    with patch.object(user_context, "NotionClient", return_value=fake) as built:
        yield db, fake, built


async def test_context_pages_flow_from_notion_edits_to_the_agent(env):
    from agent.tools import user_context

    db, fake, built = env

    # Session 1 start: sync writes both current editions.
    user_context.sync_user_context()
    assert built.call_args.kwargs.get("timeout_ms") == 3000
    assert built.call_args.kwargs.get("retry") is False

    tool = user_context.build_get_user_context_tool()
    description = tool.info.description
    assert "Knowledge OS" in description and "kos" in description
    assert "Pricing pipeline" in description
    assert "five lanes" not in description

    out = await tool._func(_ctx(), query="K O S")
    assert "Recall has five lanes." in out

    # The user edits one word in Notion; the next session's sync versions it.
    fake.bodies["page-kos"] = "Voice agent plus pipeline. Recall has six lanes."
    fake.row("page-kos")["last_edited_time"] = "2026-10-02T09:00:00.000Z"
    user_context.sync_user_context()
    out = await user_context.build_get_user_context_tool()._func(_ctx(), query="kos")
    assert "six lanes" in out and "five lanes" not in out
    versions = _versions(db, "page-kos")
    assert len(versions) == 2
    assert versions[0][1] is not None and versions[1][1] is None

    # Notion cut the export short: the flag reaches the agent.
    fake.truncated.add("page-kos")
    fake.row("page-kos")["last_edited_time"] = "2026-10-03T09:00:00.000Z"
    user_context.sync_user_context()
    out = await user_context.build_get_user_context_tool()._func(_ctx(), query="kos")
    assert "page continues" in out

    # Nothing edited: no markdown fetched, no row written.
    fake.markdown_calls.clear()
    user_context.sync_user_context()
    assert fake.markdown_calls == []
    assert len(_versions(db, "page-kos")) == 2

    # Is Active unchecked: the page leaves the tool and the name list.
    fake.row("page-pricing")["properties"]["Is Active"]["checkbox"] = False
    user_context.sync_user_context()
    tool = user_context.build_get_user_context_tool()
    assert "Pricing pipeline" not in tool.info.description
    out = await tool._func(_ctx(), query="pricing")
    assert "Knowledge OS" in out and "Airflow" not in out

    # Notion down at session start: no raise, last good edition still served.
    fake.fail = True
    user_context.sync_user_context()
    out = await user_context.build_get_user_context_tool()._func(_ctx(), query="kos")
    assert "six lanes" in out
