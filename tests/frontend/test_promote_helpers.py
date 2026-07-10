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


# ── Review fixes: conflict rule + malformed-input guard ──────────────────────


def test_resolve_name_index_direct_name_wins_over_colliding_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Correctness: a legacy alias whose text normalizes to the same key as
    # another entity's canonical name must NOT overwrite the direct-name hit.
    # Direct entity names are authoritative; aliases only fill gaps.
    _stub_resolve(
        monkeypatch,
        tmp_path,
        {
            "schema_version": 1,
            "aliases": {"Bar": "e_baz"},  # legacy alias pointing at Baz
            "entities": {
                "e_foo": {"name": "Bar", "type": "concept", "file": "bar.md"},
                "e_baz": {"name": "Baz", "type": "concept", "file": "baz.md"},
            },
            "snapshot_id": "s",
        },
    )
    # Direct name "Bar" (canonical of e_foo) must win — not the alias
    # "Bar → e_baz → Baz" that would silently misroute.
    assert data.resolve_name_index()["bar"] == "Bar"


def test_resolve_name_index_malformed_entities_returns_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # kp bug: entities emitted as a list instead of a dict. schema_version
    # still says 1. Must degrade to {}, not crash the dialog on open.
    monkeypatch.setattr(
        wiki_pages,
        "_load_resolve",
        lambda: {
            "schema_version": 1,
            "aliases": {},
            "entities": [],
            "snapshot_id": "s",
        },
    )
    assert data.resolve_name_index() == {}


def test_resolve_name_index_malformed_aliases_returns_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # kp bug: aliases as string. Direct entity names must still resolve;
    # only the aliases pass degrades.
    monkeypatch.setattr(
        wiki_pages,
        "_load_resolve",
        lambda: {
            "schema_version": 1,
            "aliases": "not a dict",
            "entities": {
                "e_ah": {"name": "Agent Harness", "type": "concept", "file": "x.md"}
            },
            "snapshot_id": "s",
        },
    )
    idx = data.resolve_name_index()
    assert idx == {"agent harness": "Agent Harness"}


# ── wiki_suggestions_for_hint: narrow exception + log signal ─────────────────


@pytest.mark.asyncio
async def test_wiki_suggestions_for_hint_logs_on_failure(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # Silent-degrade is OK for UX, but a log.warning must fire so ops can see
    # a broken retrieval path (OpenAI auth, Chroma disconnect) — otherwise
    # the feature is retrieval-blind with no diagnostic surface.
    import logging

    from knowledge import vector_store as _vector_store

    def _boom(query: str, n_results: int = 3) -> list:
        raise RuntimeError("simulated Chroma outage")

    monkeypatch.setattr(_vector_store, "search_wiki", _boom)

    with caplog.at_level(logging.WARNING, logger="frontend.data"):
        result = await data.wiki_suggestions_for_hint("some hint")

    assert result == []
    assert any(
        "wiki_suggestions_for_hint" in rec.message for rec in caplog.records
    ), f"expected a warning log; got {[r.message for r in caplog.records]}"
