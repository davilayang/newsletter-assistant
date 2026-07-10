# tests/frontend/test_promote_dialog.py
#
# Promote-canonicalize dialog: per-row status + swap + confirm-writes.
# Tests target the pure state module (build_row_states / mutations /
# chosen_entities) and the async writer (_finalise_promote). The NiceGUI
# render layer is a thin wrapper over these; DOM assertions live in the
# playwright E2E pass, not here.

from datetime import datetime, timezone

import core.notes as _notes
import pytest

from frontend import promote_dialog

# ── Fixtures ─────────────────────────────────────────────────────────────────


def _save(tmp_path, entities: list[str]):
    return _notes.save_note(
        "Body about wiki promotion.",
        "T",
        "https://x/a",
        "Medium",
        session_id="s1",
        entities=entities,
        notes_dir=tmp_path,
        now=datetime(2026, 7, 10, 10, 0, tzinfo=timezone.utc),
    )


# ── Slice 10: no-edit confirm passes hints through unchanged ─────────────────


@pytest.mark.asyncio
async def test_no_edit_confirm_writes_hints_unchanged(tmp_path, monkeypatch):
    """Default-safe (§7): Promote-with-no-edits behaves like today. Rows
    build with hint as canonical; chosen_entities returns them as-is; disk
    shows hints + promote:true."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design", "MCP"])

    rows = promote_dialog.build_row_states(
        ["AI harness design", "MCP"], resolve_index={}
    )
    chosen = promote_dialog.chosen_entities(rows)
    assert chosen == ["AI harness design", "MCP"]

    entities_row, promote_row = await promote_dialog._finalise_promote(
        path.stem, chosen
    )
    assert entities_row is not None and promote_row is not None
    assert promote_row.promote is True
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("AI harness design", "MCP")
    assert disk.promote is True


# ── Slice 8: swap writes canonical then flips promote ────────────────────────


@pytest.mark.asyncio
async def test_swap_writes_canonical_then_flips_promote(tmp_path, monkeypatch):
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design"])

    rows = promote_dialog.build_row_states(["AI harness design"], resolve_index={})
    promote_dialog.swap_to(rows[0], "Agent Harness", "e_ah")
    chosen = promote_dialog.chosen_entities(rows)
    assert chosen == ["Agent Harness"]

    await promote_dialog._finalise_promote(path.stem, chosen)
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("Agent Harness",)
    assert disk.promote is True


# ── Slice 9: two swaps to same canonical dedup at the write boundary ─────────


@pytest.mark.asyncio
async def test_two_swaps_to_same_canonical_dedup_at_write(tmp_path, monkeypatch):
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design", "coding harness"])

    rows = promote_dialog.build_row_states(
        ["AI harness design", "coding harness"], resolve_index={}
    )
    promote_dialog.swap_to(rows[0], "Agent Harness", "e_ah")
    promote_dialog.swap_to(rows[1], "Agent Harness", "e_ah")
    chosen = promote_dialog.chosen_entities(rows)
    assert chosen == ["Agent Harness", "Agent Harness"]  # not deduped yet

    await promote_dialog._finalise_promote(path.stem, chosen)
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("Agent Harness",)  # core dedup collapses


# ── Slice 11: free-text add appends a rendered row + persists on Promote ─────


@pytest.mark.asyncio
async def test_free_text_add_prepends_visible_row_and_persists(tmp_path, monkeypatch):
    """User-typed entries are the deliberate, most-salient link and go to
    the top of the list — ahead of the agent's suggested hints. Same ✕ /
    status render path applies."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["MCP"])

    rows = promote_dialog.build_row_states(["MCP"], resolve_index={})
    promote_dialog.add_free_text_row(rows, "New concept")

    # User-added row lands at the front.
    assert len(rows) == 2
    assert rows[0].hint == "New concept"
    assert rows[0].canonical == "New concept"
    assert rows[0].status == "mint"  # deliberate-mint, still a ⚠ visually
    # Free-text rows must NOT hydrate — user typed it themselves; showing
    # canonical swap chips underneath the user's own text is noise.
    assert rows[0].suggestions_loaded is True

    chosen = promote_dialog.chosen_entities(rows)
    assert chosen == ["New concept", "MCP"]

    await promote_dialog._finalise_promote(path.stem, chosen)
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("New concept", "MCP")


def test_free_text_row_removable(tmp_path):
    """A wrongly-added row must be removable via the same .removed flag."""
    rows = promote_dialog.build_row_states(["MCP"], resolve_index={})
    promote_dialog.add_free_text_row(rows, "Typo")
    rows[0].removed = True
    assert promote_dialog.chosen_entities(rows) == ["MCP"]


def test_free_text_add_stacks_newest_first(tmp_path):
    """Two adds: second one lands at the very top (LIFO), agent hints stay
    at the bottom."""
    rows = promote_dialog.build_row_states(["MCP"], resolve_index={})
    promote_dialog.add_free_text_row(rows, "first-add")
    promote_dialog.add_free_text_row(rows, "second-add")
    assert [r.hint for r in rows] == ["second-add", "first-add", "MCP"]


@pytest.mark.asyncio
async def test_hydrate_rows_skips_free_text(monkeypatch):
    """hydrate_rows must NOT query the wiki collection for user-typed rows —
    those are deliberate-mint by definition and already `suggestions_loaded`."""
    from frontend import data as _data

    calls: list[str] = []

    async def _spy(hint: str, n: int = 3) -> list[tuple[str, str]]:
        calls.append(hint)
        return []

    monkeypatch.setattr(_data, "wiki_suggestions_for_hint", _spy)

    rows = promote_dialog.build_row_states(["MCP"], resolve_index={})
    promote_dialog.add_free_text_row(rows, "User typed")

    await promote_dialog.hydrate_rows(rows)

    assert "MCP" in calls
    assert "User typed" not in calls


# ── Slice 12: per-row remove drops the entity from disk ──────────────────────


@pytest.mark.asyncio
async def test_row_remove_drops_entity_from_disk(tmp_path, monkeypatch):
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design", "MCP"])

    rows = promote_dialog.build_row_states(
        ["AI harness design", "MCP"], resolve_index={}
    )
    rows[0].removed = True
    chosen = promote_dialog.chosen_entities(rows)
    assert chosen == ["MCP"]

    await promote_dialog._finalise_promote(path.stem, chosen)
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("MCP",)


# ── Slice 13: Cancel writes nothing (no _finalise_promote call) ──────────────


def test_cancel_writes_nothing(tmp_path, monkeypatch):
    """Cancel path = build state, never call _finalise_promote. Disk state
    matches its pre-dialog snapshot exactly (file + mtime unchanged)."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design"])
    before_text = path.read_text(encoding="utf-8")
    before_mtime = path.stat().st_mtime_ns

    rows = promote_dialog.build_row_states(["AI harness design"], resolve_index={})
    promote_dialog.swap_to(rows[0], "Agent Harness", "e_ah")  # user mutation
    # Cancel → skip _finalise_promote entirely.

    assert path.read_text(encoding="utf-8") == before_text
    assert path.stat().st_mtime_ns == before_mtime


# ── Slice 14: full-degrade (empty resolve + no hits) still writes hints ──────


@pytest.mark.asyncio
async def test_full_degrade_writes_raw_hints(tmp_path, monkeypatch):
    """Nothing loaded — resolve.json empty AND every wiki suggestion query
    returned []. Rows all mint, no chips ever render, Promote writes raw
    hints. §7 default-safe."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design", "MCP"])

    rows = promote_dialog.build_row_states(
        ["AI harness design", "MCP"], resolve_index={}
    )
    for row in rows:
        promote_dialog.apply_suggestions(row, [])  # loaded, empty
    assert all(not promote_dialog.should_show_chips(r) for r in rows)

    await promote_dialog._finalise_promote(
        path.stem, promote_dialog.chosen_entities(rows)
    )
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("AI harness design", "MCP")


# ── Slice 16: resolve-side conflict — ✓ row never renders chips ──────────────


def test_resolved_row_never_shows_chips_even_with_hits(tmp_path):
    """A hint that resolves ✓ via resolve.json is authoritative; a stubbed
    non-matching vector hit must NOT surface a swap chip on that row."""
    rows = promote_dialog.build_row_states(
        ["agent harness"], resolve_index={"agent harness": "Agent Harness"}
    )
    assert rows[0].status == "resolved"
    assert rows[0].canonical == "Agent Harness"
    # Even if a vector hit lands afterwards, chips stay hidden.
    promote_dialog.apply_suggestions(rows[0], [("Something Else", "e_x")])
    assert promote_dialog.should_show_chips(rows[0]) is False


# ── Slice 17: inverse conflict — normalize-match auto-promotes ───────────────


@pytest.mark.asyncio
async def test_inverse_conflict_normalize_match_auto_promotes(tmp_path, monkeypatch):
    """A ⚠ hint whose top vector suggestion normalizes to the same text
    must silently flip to ✓ with the canonical name — no self-contradicting
    swap chip. §5.2 inverse conflict rule."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["Kimi K2.5"])

    rows = promote_dialog.build_row_states(["Kimi K2.5"], resolve_index={})
    assert rows[0].status == "mint"

    promote_dialog.apply_suggestions(rows[0], [("Kimi K2.5", "e_kimi")])
    assert rows[0].status == "resolved"
    assert rows[0].canonical == "Kimi K2.5"
    assert promote_dialog.should_show_chips(rows[0]) is False

    await promote_dialog._finalise_promote(
        path.stem, promote_dialog.chosen_entities(rows)
    )
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("Kimi K2.5",)


# ── Slice 15: per-hint search failure isolated (plan §5.2) ───────────────────


@pytest.mark.asyncio
async def test_per_hint_search_failure_isolated(monkeypatch):
    """One hint's wiki_suggestions_for_hint raises; the other hydrates
    normally. Neither raises to the caller. The refresh hook still fires
    after each row lands (per-row, not batched-at-end)."""
    from frontend import data as _data

    calls: dict[str, int] = {"refresh": 0}

    async def _boom_for_first(hint: str, n: int = 3) -> list[tuple[str, str]]:
        if hint == "boom":
            raise RuntimeError("simulated remote Chroma outage")
        return [("Agent Harness", "e_ah")]

    monkeypatch.setattr(_data, "wiki_suggestions_for_hint", _boom_for_first)

    rows = promote_dialog.build_row_states(["boom", "AI harness"], resolve_index={})

    def _refresh() -> None:
        calls["refresh"] += 1

    await promote_dialog.hydrate_rows(rows, refresh_hook=_refresh)

    # Boom row: loaded, empty; no crash bubbled up.
    assert rows[0].suggestions_loaded is True
    assert rows[0].suggestions == []
    # Other row: loaded with the real hit.
    assert rows[1].suggestions_loaded is True
    assert rows[1].suggestions == [("Agent Harness", "e_ah")]
    # Refresh hook fires per-row, not batched at the end.
    assert calls["refresh"] == 2


# ── Hydration lifecycle: refresh guarded by is_active ────────────────────────


@pytest.mark.asyncio
async def test_hydrate_skips_refresh_when_dialog_inactive(monkeypatch):
    """If the dialog was cancelled/confirmed while hydration was in flight,
    the refresh hook MUST NOT fire — the slot it targets no longer exists.
    State mutations still land (harmless on dead state); only the UI touch
    is guarded. Closes the round-3 lifecycle-race finding."""
    from frontend import data as _data

    async def _hit(hint: str, n: int = 3) -> list[tuple[str, str]]:
        return [("Agent Harness", "e_ah")]

    monkeypatch.setattr(_data, "wiki_suggestions_for_hint", _hit)

    rows = promote_dialog.build_row_states(["AI harness"], resolve_index={})
    fired: dict[str, int] = {"n": 0}

    def _refresh() -> None:
        fired["n"] += 1

    await promote_dialog.hydrate_rows(
        rows, refresh_hook=_refresh, is_active=lambda: False
    )

    assert rows[0].suggestions_loaded is True  # state still mutates
    assert fired["n"] == 0  # but UI never touched


# ── Cancellation propagates through hydrate_rows ─────────────────────────────


@pytest.mark.asyncio
async def test_hydrate_rows_cancellation_actually_propagates(monkeypatch):
    """`_deactivate` calls `hydrate_task.cancel()` on dialog close. That
    cancellation MUST propagate to the caller — not be swallowed by
    `return_exceptions=True` on `asyncio.gather`. Regression guard against
    the review's Finding #5."""
    import asyncio

    from frontend import data as _data

    async def _slow(hint: str, n: int = 3) -> list[tuple[str, str]]:
        # Sleep long enough that the outer cancel arrives first.
        await asyncio.sleep(5)
        return []

    monkeypatch.setattr(_data, "wiki_suggestions_for_hint", _slow)

    rows = promote_dialog.build_row_states(["one", "two", "three"], resolve_index={})
    task = asyncio.create_task(promote_dialog.hydrate_rows(rows))
    await asyncio.sleep(0.05)  # let hydrate get past the gather start
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task


# ── Slice 18: promote-during-hydration fires with on-screen state ────────────


@pytest.mark.asyncio
async def test_promote_during_hydration_uses_on_screen_state(tmp_path, monkeypatch):
    """User hits Promote before any suggestion has loaded. Row still
    reports hint as canonical; disk writes the hint unchanged; promote
    flips. Any late-arriving suggestion has no observable effect on disk."""
    monkeypatch.setattr(_notes, "NOTES_DIR", tmp_path)
    path = _save(tmp_path, ["AI harness design", "MCP"])

    rows = promote_dialog.build_row_states(
        ["AI harness design", "MCP"], resolve_index={}
    )
    assert all(r.status == "mint" and not r.suggestions_loaded for r in rows)

    chosen = promote_dialog.chosen_entities(rows)
    await promote_dialog._finalise_promote(path.stem, chosen)
    disk = _notes.read_note(path.stem, notes_dir=tmp_path)
    assert disk is not None
    assert disk.entities == ("AI harness design", "MCP")
    assert disk.promote is True
