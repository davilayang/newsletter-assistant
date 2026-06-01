# tests/test_backfill_core_llm_calls.py
#
# Pins the parsing primitives in scripts/backfill_core_llm_calls.py.
# End-to-end run is exercised manually against data/sessions.db (see script docstring).

import importlib.util
import sqlite3

from pathlib import Path

import pytest


@pytest.fixture()
def script_module():
    """Load the backfill script as a module (it lives under scripts/ not src/)."""
    here = Path(__file__).parent.parent
    spec = importlib.util.spec_from_file_location(
        "backfill_core_llm_calls",
        here / "scripts" / "backfill_core_llm_calls.py",
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_content_id_prefix_regex_extracts_id(script_module):
    sample = "[content_id: youtube::https://youtu.be/lSTYM66sMis]\n\n<extraction>\nfoo\n</extraction>"
    m = script_module.CONTENT_ID_PREFIX_RE.match(sample)
    assert m is not None
    assert m.group(1).strip() == "youtube::https://youtu.be/lSTYM66sMis"


def test_extraction_wrapper_regex_strips_wrapper(script_module):
    sample = "[content_id: medium::abc]\n\n<extraction>\nCore idea: X\n\nAnother section: Y\n</extraction>"
    m = script_module.EXTRACTION_WRAPPER_RE.search(sample)
    assert m is not None
    assert m.group(1).strip() == "Core idea: X\n\nAnother section: Y"


def test_no_wrapper_match_when_missing(script_module):
    sample = "[content_id: medium::abc]\n\nShort content (no extraction fired)"
    assert script_module.EXTRACTION_WRAPPER_RE.search(sample) is None


def test_extract_content_tools_set(script_module):
    assert "fetch_user_content" in script_module.EXTRACT_CONTENT_TOOLS
    assert "fetch_subscription_item" in script_module.EXTRACT_CONTENT_TOOLS
    assert "list_subscription_sources" not in script_module.EXTRACT_CONTENT_TOOLS


def test_ask_about_tools_set(script_module):
    assert script_module.ASK_ABOUT_TOOLS == frozenset({"ask_about_content"})


def test_iter_candidate_tool_calls_filters_predeploy_extract_ask_only(
    script_module, tmp_path
):
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as con:
        con.executescript(
            """
            CREATE TABLE tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                is_error INTEGER NOT NULL DEFAULT 0,
                timestamp TEXT NOT NULL
            );
            INSERT INTO tool_calls (session_id, tool_name, arguments, result, is_error, timestamp) VALUES
              ('s1', 'fetch_user_content', '{}', 'ok', 0, '2026-05-29T22:00:00+00:00'),
              ('s2', 'list_subscription_sources', '{}', 'ok', 0, '2026-05-29T22:00:00+00:00'),
              ('s3', 'ask_about_content', '{}', 'answer', 0, '2026-05-29T22:00:00+00:00'),
              ('s4', 'fetch_user_content', '{}', NULL, 0, '2026-05-29T22:00:00+00:00'),
              ('s5', 'fetch_user_content', '{}', 'err', 1, '2026-05-29T22:00:00+00:00'),
              ('s6', 'fetch_user_content', '{}', 'ok', 0, '2026-07-01T00:00:00+00:00');
            """
        )
        rows = list(script_module.iter_candidate_tool_calls(con))
    sessions = [r[1] for r in rows]
    assert sessions == ["s1", "s3"]


def test_iter_candidate_tool_calls_excludes_non_sub_agent_tools(
    script_module, tmp_path
):
    db = tmp_path / "t.db"
    with sqlite3.connect(db) as con:
        con.executescript(
            """
            CREATE TABLE tool_calls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                is_error INTEGER NOT NULL DEFAULT 0,
                timestamp TEXT NOT NULL
            );
            INSERT INTO tool_calls (session_id, tool_name, arguments, result, is_error, timestamp) VALUES
              ('s1', 'fetch_subscription_item', '{}', 'ok', 0, '2026-05-29T22:00:00+00:00'),
              ('s2', 'save_note', '{}', 'ok', 0, '2026-05-29T22:00:00+00:00'),
              ('s3', 'fetch_subscription', '{}', 'ok', 0, '2026-05-29T22:00:00+00:00');
            """
        )
        rows = list(script_module.iter_candidate_tool_calls(con))
    tool_names = {r[2] for r in rows}
    assert tool_names == {"fetch_subscription_item"}


def test_v032_deploy_ts_constant_is_fixed(script_module):
    """The deploy cutoff is load-bearing — derived row-source classification
    depends on it. Pin against accidental change."""
    assert script_module.V032_DEPLOY_TS == "2026-06-01T19:10:13Z"
