# tests/knowledge/test_wiki_pages.py
#
# NA reads kp's synthesized wiki (rendered .md pages + _index/resolve.json) off
# the RO /kp-data bind mount. These tests build a tmp wiki dir mirroring the
# real prod shape (frontmatter contract from kp domains/wiki/io.py) and point
# the adapter's `_wiki_dir` seam at it — no network, no kp import.

import json
import logging

from pathlib import Path

import pytest

from knowledge import wiki_pages

_PAGE = """\
---
entity_id: e_abc
title: Kimi K2.5
entity_type: concept
summary: Kimi K2.5 is an open-source LLM with a 256K token context window.
aliases: [Kimi K2.5]
related: [e_rel]
sources: ['medium::https://example.com/a', 'medium::https://example.com/b']
num_sources: 5
updated_at: 2026-06-22
---

## Overview

Kimi K2.5 is a community-favourite open-source model.

## Technical Highlights

- Context Window: 256K tokens
- Coding: 76.8% on SWE-bench Verified
"""


def _build_wiki(tmp: Path, *, page: str = _PAGE, resolve: dict | None = None) -> Path:
    """Write a wiki dir with one page + _index/resolve.json; return the dir."""
    wiki = tmp / "wiki"
    (wiki / "_index").mkdir(parents=True)
    (wiki / "kimi_k2_5-abc.md").write_text(page, encoding="utf-8")
    if resolve is None:
        resolve = {
            "schema_version": 1,
            "aliases": {"kimi k2.5": "e_abc", "kimi": "e_abc"},
            "entities": {
                "e_abc": {
                    "name": "Kimi K2.5",
                    "type": "concept",
                    "file": "kimi_k2_5-abc.md",
                    "num_sources": 5,
                    "page_hash": "H1",
                },
                "e_rel": {
                    "name": "MiniMax M2.5",
                    "type": "concept",
                    "file": "minimax-rel.md",
                    "num_sources": 2,
                    "page_hash": "H2",
                },
            },
            "snapshot_id": "snap1",
        }
    (wiki / "_index" / "resolve.json").write_text(json.dumps(resolve), encoding="utf-8")
    return wiki


@pytest.fixture()
def wiki_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    wiki = _build_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    return wiki


def test_fetch_entity_returns_structured_page(wiki_dir: Path) -> None:
    page = wiki_pages.fetch_entity("e_abc")

    assert page is not None
    assert page.title == "Kimi K2.5"
    assert page.entity_type == "concept"
    assert page.num_sources == 5
    assert "256K" in page.summary
    # `related` entity_ids resolved to titles via resolve.json.
    assert page.related == ["MiniMax M2.5"]
    assert page.sources == [
        "medium::https://example.com/a",
        "medium::https://example.com/b",
    ]
    assert page.stale is False


# ── failure modes (FM1 pruned, FM2 stale hash, FM3 no resolve) ────────────────


def test_fetch_entity_unknown_id_returns_none(wiki_dir: Path) -> None:
    # FM1: id pruned below the page-worthiness floor / never existed.
    assert wiki_pages.fetch_entity("e_nope") is None


def test_fetch_entity_missing_file_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM1: resolve points at a rendered file that isn't on disk (re-slug/prune
    # mid-sweep). Build a resolve whose file doesn't exist.
    resolve = {
        "schema_version": 1,
        "aliases": {"ghost": "e_ghost"},
        "entities": {
            "e_ghost": {
                "name": "Ghost",
                "type": "concept",
                "file": "does-not-exist.md",
                "num_sources": 3,
                "page_hash": "H9",
            }
        },
        "snapshot_id": "snap9",
    }
    wiki = _build_wiki(tmp_path, resolve=resolve)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    assert wiki_pages.fetch_entity("e_ghost") is None


def test_fetch_entity_hash_mismatch_marks_stale(wiki_dir: Path) -> None:
    # FM2: the page was re-rendered since the vector was indexed. Still return
    # it (degrade, don't drop) but flag stale.
    page = wiki_pages.fetch_entity("e_abc", expected_page_hash="OLD_HASH")
    assert page is not None
    assert page.stale is True


def test_load_resolve_missing_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM3: no resolve.json (pre-bridge kp checkout, or before first sweep).
    bare = tmp_path / "wiki"
    bare.mkdir()
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: bare)
    assert wiki_pages._load_resolve() is None
    assert wiki_pages.fetch_entity("e_abc") is None


def test_load_resolve_unset_dir_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # FM3: SIBLING_DATA_DIR unset -> wiki dir None.
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: None)
    assert wiki_pages._load_resolve() is None


def test_load_resolve_unsupported_schema_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # FM3: kp bumped resolve.json past what this adapter reads; refuse to guess
    # the new shape. Version 3 stands in for "some future bump" — 1 and 2 are
    # both understood, so neither can carry this guard.
    resolve = {"schema_version": 3, "aliases": {}, "entities": {}}
    wiki = _build_wiki(tmp_path, resolve=resolve)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages._load_resolve() is None


def test_load_resolve_accepts_schema_version_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # knowledge-pipeline bumps resolve.json to 2 when it renames the derived-
    # claim flag. Rejecting 2 blacks out wiki recall entirely — silently, since
    # _load_resolve returns None rather than raising — so this adapter must
    # already accept it before that pipeline change deploys.
    resolve = {"schema_version": 2, "aliases": {}, "entities": {}}
    wiki = _build_wiki(tmp_path, resolve=resolve)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages._load_resolve() == resolve


# ── malformed-input guards (never raise, always degrade to None) ──────────────


def test_fetch_entity_invalid_yaml_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A page whose frontmatter is not valid YAML must degrade, not raise.
    bad = "---\nentity_id: e_abc\ntitle: [unclosed\n---\n\nbody\n"
    wiki = _build_wiki(tmp_path, page=bad)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages.fetch_entity("e_abc") is None


def test_fetch_entity_missing_frontmatter_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A page with no frontmatter delimiter is unusable -> None.
    wiki = _build_wiki(tmp_path, page="just a body, no frontmatter\n")
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages.fetch_entity("e_abc") is None


def test_fetch_entity_id_mismatch_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The page's own frontmatter id contradicts the resolve pointer (corruption)
    # -> drop rather than attribute the wrong entity's claims.
    page = _PAGE.replace("entity_id: e_abc", "entity_id: e_someone_else")
    wiki = _build_wiki(tmp_path, page=page)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages.fetch_entity("e_abc") is None


def test_fetch_entity_malformed_resolve_entry_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A resolve entry missing its `file` key -> None, no KeyError.
    resolve = {
        "schema_version": 1,
        "aliases": {"broken": "e_broken"},
        "entities": {"e_broken": {"name": "Broken", "type": "concept"}},
        "snapshot_id": "snapX",
    }
    wiki = _build_wiki(tmp_path, resolve=resolve)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)
    assert wiki_pages.fetch_entity("e_broken") is None


# ── Derived-bearing pages ────────────────────────────────────────────────────
#
# Fixture mirrors the kp wiki-render shape for entities carrying a promoted
# user note. It pins the LEGACY single-key form — `has_derived: true` on the
# resolve.json entity entry
# and a `## From my notes` body section on the .md. NA reads them so recall +
# MCP surface the user's own synthesis, typed-separate from Reported/Opinion
# (framing §7). A companion drift-guard against a real prod snapshot lives at
# `test_fetch_entity_against_real_prod_snapshot` below.

_DERIVED_PAGE = """\
---
entity_id: e_ah
title: Agent Harness
entity_type: concept
summary: Runtime scaffolding around an agent's core loop.
aliases: [agent harness]
related: []
sources: ['medium::https://example.com/harness']
num_sources: 2
updated_at: 2026-07-08
---

## Reported

- Harnesses coordinate tool binding, memory, and turn shape.

## Opinion

- The prompt is the harness's shortest-lived surface.

## From my notes

- <2026-07-05 note> — the framework distils across HARNESS.md +
  progressive disclosure; the harness is what survives when the model swaps.
"""


def _build_derived_wiki(tmp: Path) -> Path:
    resolve = {
        "schema_version": 1,
        "aliases": {"agent harness": "e_ah"},
        "entities": {
            "e_ah": {
                "name": "Agent Harness",
                "type": "concept",
                "file": "agent-harness-ah.md",
                "num_sources": 2,
                "page_hash": "H_AH",
                "has_derived": True,
            }
        },
        "snapshot_id": "snap_ah",
    }
    wiki = tmp / "wiki"
    (wiki / "_index").mkdir(parents=True)
    (wiki / "agent-harness-ah.md").write_text(_DERIVED_PAGE, encoding="utf-8")
    (wiki / "_index" / "resolve.json").write_text(json.dumps(resolve), encoding="utf-8")
    return wiki


def test_fetch_entity_surfaces_has_derived_true(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `has_derived` lives on the resolve.json entity entry, NOT the .md
    # frontmatter. NA reads it from resolve so recall can present "From my
    # notes" as user synthesis, typed-separate from Reported/Opinion
    # (framing §7).
    wiki = _build_derived_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    page = wiki_pages.fetch_entity("e_ah")
    assert page is not None
    assert page.has_derived is True


def test_fetch_entity_warns_when_no_user_claims_key_is_recognised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    # The one way this adapter can be silently WRONG rather than silently empty.
    # kp writes `has_user_claims` and the legacy `has_derived` today, both at
    # schema 1. If it ever ships a THIRD spelling, every page would report no
    # promoted user claims
    # while looking otherwise healthy, and recall would quietly stop advertising
    # user synthesis. The page must still serve (a missing flag is not a reason
    # to lose wiki recall), but it must say so in the log.
    wiki = _build_derived_wiki(tmp_path)
    resolve_path = wiki / "_index" / "resolve.json"
    resolve = json.loads(resolve_path.read_text(encoding="utf-8"))
    resolve["schema_version"] = 2
    del resolve["entities"]["e_ah"]["has_derived"]
    resolve["entities"]["e_ah"][
        "has_promoted_notes"
    ] = True  # a spelling we did not anticipate
    resolve_path.write_text(json.dumps(resolve), encoding="utf-8")
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    with caplog.at_level(logging.WARNING):
        page = wiki_pages.fetch_entity("e_ah")

    assert page is not None  # still serves the page
    assert page.has_derived is False  # honest about what it could not read
    assert "e_ah" in caplog.text and "user-claims" in caplog.text


def test_fetch_entity_reads_has_user_claims_after_the_legacy_key_is_dropped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The POST-DROP shape. kp added `has_user_claims` at schema 1 alongside
    # `has_derived` — it never renamed anything — and reserves the schema 2 bump
    # for the release that DROPS the legacy key. This pins that future sidecar:
    # new key only, version 2. NA keeps its own field and its public MCP key
    # named `has_derived`, so the page still advertises user-authored synthesis
    # instead of silently reading as source-only.
    wiki = _build_derived_wiki(tmp_path)
    resolve_path = wiki / "_index" / "resolve.json"
    resolve = json.loads(resolve_path.read_text(encoding="utf-8"))
    resolve["schema_version"] = 2
    del resolve["entities"]["e_ah"]["has_derived"]
    resolve["entities"]["e_ah"]["has_user_claims"] = True
    resolve_path.write_text(json.dumps(resolve), encoding="utf-8")
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    page = wiki_pages.fetch_entity("e_ah")
    assert page is not None
    assert page.has_derived is True


def test_fetch_entity_splits_body_into_sections(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Body split by `## <Section>` headers into a normalised dict so recall +
    # MCP can present the "From my notes" text as the user's own synthesis,
    # typed-separate from Reported/Opinion (framing §7).
    wiki = _build_derived_wiki(tmp_path)
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    page = wiki_pages.fetch_entity("e_ah")
    assert page is not None
    assert "framework distils across HARNESS.md" in page.sections["from_my_notes"]
    assert "Harnesses coordinate tool binding" in page.sections["reported"]
    assert "prompt is the harness's shortest-lived surface" in page.sections["opinion"]


# ── Drift-guard against a real prod snapshot ─────────────────────────────────
# Frozen copy of one prod entity carrying a promoted note. Guards against
# silent kp-side render-shape drift breaking NA's parser. Refresh via ssh
# pull when kp changes the render contract.
#
# PROVENANCE CAVEAT: the entity entry's `has_user_claims` key was added BY HAND
# to track kp 0.36.8, which is merged but not yet deployed — so this file now
# predicts the producer shape rather than purely recording it. Re-pull once
# 0.36.8 is live and this becomes evidence again. `snapshot_id` is left exactly
# as prod emitted it: the file is a one-entity slice of a many-entity payload,
# so the hash never reproduced from these contents anyway, and nothing in this
# repo reads it.

_SNAPSHOT_DIR = Path(__file__).parent / "fixtures" / "wiki_snapshot"
_SNAPSHOT_ENTITY_ID = "e_3ddfee787f164aa2"


def test_fetch_entity_against_real_prod_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: _SNAPSHOT_DIR)
    page = wiki_pages.fetch_entity(_SNAPSHOT_ENTITY_ID)
    assert page is not None
    assert page.title == "Agent harness"
    assert page.has_derived is True
    assert "from_my_notes" in page.sections
    assert "reported" in page.sections
    assert page.summary.startswith("An agent harness is")


def test_prod_snapshot_mirrors_the_current_producer_shape() -> None:
    # The frozen snapshot exists to catch kp shape drift, so it has to track what
    # kp ACTUALLY emits. Since kp 0.36.8 that is both spellings of the
    # user-claims flag — `has_user_claims` plus the legacy `has_derived`, same
    # value. If the fixture keeps only the legacy key, every prod-shaped
    # assertion below exercises the FALLBACK branch while 100% of production
    # takes the primary one, and the branch that actually runs has no
    # prod-shaped coverage at all.
    # Scope: the ENTITY ENTRY's flag keys. kp also writes a top-level
    # `generated_at` this slice omits; nothing reads it, so it is not guarded.
    resolve = json.loads((_SNAPSHOT_DIR / "_index" / "resolve.json").read_text())
    ent = resolve["entities"][_SNAPSHOT_ENTITY_ID]
    assert "has_user_claims" in ent, "fixture predates kp 0.36.8's dual-key sidecar"
    assert ent["has_user_claims"] == ent["has_derived"]


def test_has_user_claims_wins_when_the_two_spellings_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `_USER_CLAIMS_KEYS` is an ORDERED preference, not a set: `has_user_claims`
    # is the name that says what the flag means, `has_derived` only survives so a
    # producer rollback still finds a key. Production writes both with the same
    # value, so nothing else can distinguish the branches — reverse the tuple and
    # every other test still passes. This makes them disagree, which is the only
    # way the precedence is pinned at all.
    wiki = _build_derived_wiki(tmp_path)
    resolve_path = wiki / "_index" / "resolve.json"
    resolve = json.loads(resolve_path.read_text(encoding="utf-8"))
    resolve["entities"]["e_ah"]["has_user_claims"] = True
    resolve["entities"]["e_ah"]["has_derived"] = False
    resolve_path.write_text(json.dumps(resolve), encoding="utf-8")
    monkeypatch.setattr(wiki_pages, "_wiki_dir", lambda: wiki)

    page = wiki_pages.fetch_entity("e_ah")
    assert page is not None
    assert page.has_derived is True  # the primary key won, not the legacy one
