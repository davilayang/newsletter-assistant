# tests/frontend/test_promote_helpers.py
#
# Facade helpers for the promote-canonicalize dialog: name normalization,
# resolve.json → normalized name → canonical index, per-hint wiki suggestions.


from pathlib import Path

import pytest

from frontend import data
from knowledge import wiki_pages


def test_normalize_name_golden_pairs_match_kp() -> None:
    # Locks the whitespace-collapse contract against kp's normalize_name.
    # Source: knowledge-pipeline/packages/domains/src/domains/wiki/identity.py.
    assert data.normalize_name("Agent Harness") == "agent harness"
    assert data.normalize_name("Agent   Harness") == "agent harness"
    assert data.normalize_name("  Kimi K2.5  ") == "kimi k2.5"
    assert data.normalize_name("MCP") == "mcp"


# ── resolve_name_index ───────────────────────────────────────────────────────


def _stub_resolve(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, payload: dict
) -> None:
    """Stub wiki_pages._load_resolve to return payload as-is."""
    monkeypatch.setattr(wiki_pages, "_load_resolve", lambda: payload)


def test_resolve_name_index_direct_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_resolve(
        monkeypatch,
        tmp_path,
        {
            "schema_version": 1,
            "aliases": {},
            "entities": {
                "e_ah": {"name": "Agent Harness", "type": "concept", "file": "x.md"}
            },
            "snapshot_id": "s",
        },
    )
    assert data.resolve_name_index()["agent harness"] == "Agent Harness"


def test_resolve_name_index_alias_two_hop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_resolve(
        monkeypatch,
        tmp_path,
        {
            "schema_version": 1,
            "aliases": {"kimi": "e_abc"},
            "entities": {
                "e_abc": {"name": "Kimi K2.5", "type": "concept", "file": "x.md"}
            },
            "snapshot_id": "s",
        },
    )
    assert data.resolve_name_index()["kimi"] == "Kimi K2.5"


def test_resolve_name_index_whitespace_collapse_in_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Canonical name retains original spacing; lookup key normalises.
    _stub_resolve(
        monkeypatch,
        tmp_path,
        {
            "schema_version": 1,
            "aliases": {},
            "entities": {
                "e_ah": {"name": "Agent   Harness", "type": "concept", "file": "x.md"}
            },
            "snapshot_id": "s",
        },
    )
    assert data.resolve_name_index()["agent harness"] == "Agent   Harness"


def test_resolve_name_index_no_resolve_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(wiki_pages, "_load_resolve", lambda: None)
    assert data.resolve_name_index() == {}
