"""Nothing the voice agent reads may describe a surface that no longer exists.

The agent sees two bodies of text on every turn: the main system prompt, and the
tool schemas (each tool's description AND each argument's description). They are
written at different times by different hands, and there is no compiler between
them and reality — a retired feature leaves its instructions behind, and the
model keeps acting on them.

Three shipped defects of exactly this kind, all found by hand in one day:
`v7` routed users to the in-app research panel, retired at 0.41.0; two fetch
docstrings promised a "Likely follow-up questions" extraction section that
`narrative_v1.md` is explicitly told not to emit; `ask_about_content` told the
model to reach for it when the user pushed past the "Topic Card", off by default
since 0.46.7.

Each ban below carries a guard test asserting the ban is still *justified*, so a
term does not stay banned after the feature it names comes back.
"""

import re

import pytest

from core.config import Settings
from core.prompts import get_prompt
from eval.merge_gates.turn_decisions.helpers import extract_tool_schemas


def _model_visible_texts(all_tools: list) -> dict[str, str]:
    """Every string the main agent can see, keyed by where it comes from."""
    body = get_prompt("main_agent", Settings().main_agent_prompt_label)
    texts = {"main_agent prompt": body}
    for schema in extract_tool_schemas(all_tools):
        fn = schema["function"]
        texts[f"{fn['name']} description"] = fn.get("description", "")
        props = (fn.get("parameters") or {}).get("properties") or {}
        for arg, spec in props.items():
            texts[f"{fn['name']}.{arg} description"] = spec.get("description", "") or ""
    return texts


def _flatten(text: str) -> str:
    """Collapse whitespace so a term wrapped across lines still matches.

    Both fetch docstrings wrap the phrase as "Likely follow-up\nquestions"; a
    literal substring check silently misses it, which is how the dead promise
    survived two hand searches.
    """
    return re.sub(r"\s+", " ", text).lower()


def _assert_absent(all_tools: list, term: str, why: str) -> None:
    needle = _flatten(term)
    hits = [
        where
        for where, text in _model_visible_texts(all_tools).items()
        if needle in _flatten(text)
    ]
    assert not hits, f"{term!r} still visible to the agent in {hits}. {why}"


def test_no_reference_to_the_retired_research_panel(all_tools):
    _assert_absent(
        all_tools,
        "research panel",
        "The in-app research panel was retired at 0.41.0; the apply ramp is "
        "save_brief plus an external agentic-CLI session. No tool implements it.",
    )


def test_no_promise_of_the_follow_up_questions_extraction_section(all_tools):
    _assert_absent(
        all_tools,
        "Likely follow-up questions",
        "The three-call extraction split moved follow-ups to their own call, "
        "published to the frontend as chips. They never enter the agent's "
        "context, so promising the section sends the model looking for nothing.",
    )


def test_the_follow_up_questions_ban_is_still_justified():
    """Guard: if the extraction starts emitting the section again, relax the ban."""
    narrative = get_prompt("extraction", Settings().extraction_narrative_prompt_label)
    assert "likely follow-up questions:" not in _flatten(narrative), (
        "narrative_v1 now emits a follow-up questions section — the ban in "
        "test_no_promise_of_the_follow_up_questions_extraction_section is stale."
    )


@pytest.mark.parametrize("card", ["Topic Card", "Profile Card"])
def test_no_instruction_about_a_card_that_is_never_injected(all_tools, card):
    settings = Settings()
    injected = {
        "Topic Card": settings.inject_topic_card,
        "Profile Card": settings.inject_profile_card,
    }[card]
    if injected:
        pytest.skip(f"{card} injection is on; instructions about it are legitimate")
    _assert_absent(
        all_tools,
        card,
        f"{card} injection is off by default, so the agent is told how to use "
        "an input it never receives — which invites it to invent one.",
    )
