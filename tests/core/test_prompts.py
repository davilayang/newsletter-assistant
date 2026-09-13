# tests/core/test_prompts.py

import pytest

from core.prompts import (
    PROMPT_LABELS,
    discover_labels,
    get_prompt,
    strip_design_notes,
)
from core.prompts.loader import _PROMPTS_DIR as PROMPTS_DIR


def test_v4_extraction_prompt_contains_topic_card_section() -> None:
    """v4 adds a `## Topic Card` JSON block on top of v3's sections."""
    body = get_prompt("extraction", "v4")
    assert "## Topic Card" in body
    for key in (
        "title",
        "core_mechanism",
        "best_example",
        "second_example",
        "main_tension",
        "transferable_pattern",
        "candidate_tie_backs",
    ):
        assert f'"{key}"' in body, f"missing key in v4 template: {key}"


def test_v3_prompt_unchanged_does_not_contain_topic_card() -> None:
    """Old extractions under v3 stay as-is — Topic Card is v4-only."""
    body = get_prompt("extraction", "v3")
    assert "## Topic Card" not in body


def test_main_agent_v1_loads_with_design_notes_stripped() -> None:
    """main_agent/v1.md has a design-notes header; loader strips it before the body."""
    body = get_prompt("main_agent", "v1")
    assert body.startswith("You are a personal reading assistant")
    assert "design notes" not in body.lower()


def test_session_summary_v1_loads_with_design_notes_stripped() -> None:
    """session_summary/v1.md carries the prompt body the summariser actually uses."""
    body = get_prompt("session_summary", "v1")
    assert body.startswith("Summarize a voice session")
    assert "design notes" not in body.lower()


def test_current_meta_label_resolves_via_settings(monkeypatch) -> None:
    """`label='current'` looks up the family-specific Settings field."""
    from core import config as core_config

    monkeypatch.setattr(core_config.settings, "main_agent_prompt_label", "v1")
    assert get_prompt("main_agent", "current") == get_prompt("main_agent", "v1")

    monkeypatch.setattr(core_config.settings, "extraction_narrative_prompt_label", "v4")
    assert get_prompt("extraction", "current") == get_prompt("extraction", "v4")


def test_current_meta_label_re_resolves_after_settings_change(monkeypatch) -> None:
    """`'current'` must re-read settings on every call — not freeze on first.

    Regression guard: an earlier iteration cached `(family, 'current')` as
    the cache key, which silently returned the stale body when settings
    were monkeypatched mid-test. The loader is now uncached on purpose.
    """
    from core import config as core_config

    monkeypatch.setattr(core_config.settings, "extraction_narrative_prompt_label", "v3")
    first = get_prompt("extraction", "current")
    assert first == get_prompt("extraction", "v3")

    monkeypatch.setattr(core_config.settings, "extraction_narrative_prompt_label", "v4")
    second = get_prompt("extraction", "current")
    assert second == get_prompt("extraction", "v4")
    assert first != second


def test_unknown_label_raises_keyerror() -> None:
    with pytest.raises(KeyError, match="extraction"):
        get_prompt("extraction", "v999")
    with pytest.raises(KeyError, match="main_agent"):
        get_prompt("main_agent", "does_not_exist")


def test_unknown_family_with_current_label_raises_keyerror() -> None:
    """`'current'` against an unregistered family fails at resolve time."""
    with pytest.raises(KeyError, match="unknown prompt family"):
        get_prompt("bad_family", "current")


def test_discover_labels_main_agent_contains_v1() -> None:
    """Guards against accidental deletion of the only shipped main_agent prompt."""
    assert "v1" in discover_labels("main_agent")


def test_discover_labels_session_summary_contains_v1() -> None:
    """Guards against accidental deletion of the only shipped session_summary prompt."""
    assert "v1" in discover_labels("session_summary")


def test_discover_labels_extraction_contains_full_history() -> None:
    """Guards against accidental deletion of legacy extraction prompts."""
    labels = discover_labels("extraction")
    for label in ("v0_legacy", "v1", "v2", "v3", "v4"):
        assert label in labels, f"missing extraction label: {label}"


def test_prompt_labels_includes_current_meta_label() -> None:
    """`PROMPT_LABELS[family]` exposes the `"current"` meta-label."""
    assert "current" in PROMPT_LABELS["main_agent"]
    assert "current" in PROMPT_LABELS["extraction"]
    assert "current" in PROMPT_LABELS["session_summary"]


def test_articulation_coach_v1_loads_with_design_notes_stripped() -> None:
    """articulation/coach_v1.md is the multi-turn apply-coach prompt; loader strips the notes header."""
    body = get_prompt("articulation", "coach_v1")
    assert body.startswith("You are an application coach")
    assert "design notes" not in body.lower()


def test_articulation_current_resolves_via_settings(monkeypatch) -> None:
    """`label='current'` for articulation reads settings.articulation_coach_prompt_label."""
    from core import config as core_config

    monkeypatch.setattr(
        core_config.settings,
        "articulation_coach_prompt_label",
        "coach_v1",
        raising=False,
    )
    assert get_prompt("articulation", "current") == get_prompt(
        "articulation", "coach_v1"
    )


def test_prompt_labels_includes_articulation_family() -> None:
    """PROMPT_LABELS discovery picks up the articulation family and its labels."""
    assert "articulation" in PROMPT_LABELS
    assert "coach_v1" in PROMPT_LABELS["articulation"]
    assert "current" in PROMPT_LABELS["articulation"]


def test_main_agent_v6_routes_apply_asks_to_coaching_tool() -> None:
    """v6 = v5 + the one-line apply-ask routing pointer (P1c) — measured
    load-bearing: docstring-only routing collapses (11/13 -> 2/13 on
    explicit-verb asks in the 2026-07-08 fire-rate matrix). v5 stays
    line-free as the A/B baseline."""
    body = get_prompt("main_agent", "v6")
    assert "start_apply_coaching" in body
    assert "start_apply_coaching" not in get_prompt("main_agent", "v5")


def test_strip_design_notes_removes_html_comments_from_the_body() -> None:
    """`<!-- ... -->` is an author's aside to whoever edits the prompt, not an
    instruction: the model must never receive it.

    Design notes above the `---` are already discarded, but a question about a
    rule belongs next to that rule, not in a header far from it. HTML comments
    are the in-body equivalent and are stripped wherever they appear.
    """
    body = strip_design_notes(
        "notes\n---\nSpeak in units.\n"
        "<!--do we still need this? build an eval before dropping-->\n"
        "Name the source.\n"
    )
    assert "<!--" not in body
    assert "build an eval" not in body
    assert "Speak in units." in body
    assert "Name the source." in body


def test_strip_design_notes_removes_a_comment_spanning_lines() -> None:
    """An aside long enough to need its own paragraph is still an aside.

    `_HTML_COMMENT` carries `re.DOTALL` for this: a question about a rule
    usually runs to a few lines, and a line-bounded pattern would leave the
    middle of it in the prompt while removing the delimiters.
    """
    body = strip_design_notes(
        "notes\n---\nSpeak in units.\n"
        "<!--\n"
        "  do these two rules earn their place?\n"
        "  build an eval, then test dropping them\n"
        "-->\n"
        "Name the source.\n"
    )
    assert "<!--" not in body and "-->" not in body
    assert "earn their place" not in body
    assert "Speak in units." in body
    assert "Name the source." in body


def test_an_all_caps_doc_in_a_family_directory_is_not_a_prompt_label() -> None:
    """`main_agent/WORKBOOK.md` is a how-to for prompt authors, not a prompt.

    Labels are discovered by globbing `<family>/*.md`, so any documentation
    filed beside the prompts becomes selectable — and
    `MAIN_AGENT_PROMPT_LABEL=WORKBOOK` would send that document to the model as
    the agent's entire system prompt. ALL-CAPS stems are the repo's convention
    for documentation (`README`, `STYLEGUIDE`, `CHANGELOG`); version labels
    (`v9`, `v4-no-policy`, `coach_v1`) never are.
    """
    assert (PROMPTS_DIR / "main_agent" / "WORKBOOK.md").exists(), (
        "the file this guard is about has moved; keep the guard and point it at "
        "whatever documentation now sits in a family directory, or drop both"
    )
    assert "WORKBOOK" not in discover_labels("main_agent")
    assert "WORKBOOK" not in PROMPT_LABELS["main_agent"]
    # Absence from the discovery tuple is not enforcement: `get_prompt` builds
    # its path from the label and never consults that tuple, so the env var is
    # the path that has to refuse.
    with pytest.raises(KeyError):
        get_prompt("main_agent", "WORKBOOK")
