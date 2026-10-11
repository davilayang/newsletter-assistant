"""Every probe names the prompt rules it guards, and every name resolves.

Needs no API key: this reads the fixture corpus and the prompt file, nothing
else, so it runs in `poe check` alongside the rest of the suite rather than
skipping with the LLM-driven probes.

Two failures it exists to catch, both seen in this corpus:

- A probe naming a rule the prompt no longer has. When a rule is deleted its
  anchor goes with it, so the probe fails here instead of continuing to pass
  against nothing. `angleless_fetch_opening__says_count_and_fork` kept
  demanding a spoken count for weeks after v9 replaced that rule with a ban on
  speaking one, and nothing connected the two; it was deleted on 2026-09-07.
- A probe with no ids at all, which cannot be reviewed for coverage without
  re-reading its assertions — the hand re-derivation the ids exist to end.
"""

import re

from core.prompts import prompt_path
from eval.merge_gates.turn_decisions.loader import load_probes

# Resolved from the DEFAULT label, never named here: a probe guards the rules the
# agent actually runs, and a hardcoded filename desynchronises silently on a bump.
_PROMPT = prompt_path("main_agent", "current")


def _anchored_ids() -> set[str]:
    return set(re.findall(r"policy_id:\s*([a-z_.]+)", _PROMPT.read_text()))


def test_prompt_carries_policy_anchors():
    assert _anchored_ids(), f"{_PROMPT} carries no policy_id anchors"


def test_every_policy_id_resolves_to_an_anchor_in_the_prompt():
    anchored = _anchored_ids()
    unknown = {
        p.name: sorted(set(p.policy_ids) - anchored)
        for p in load_probes()
        if set(p.policy_ids) - anchored
    }
    assert not unknown, f"probes naming a rule the prompt does not have: {unknown}"


def test_only_known_probes_may_carry_no_policy_id():
    """An empty list is a claim that no prompt rule backs this probe.

    One probe makes it today, and it is a finding rather than an oversight:
    `post_save_turn__names_what_was_saved` asserts that the turn after a save
    names the artefact, and v9 anchors no rule for that. The nearest id,
    `action.clarify_marker`, governs how a clarifying question opens — it was
    briefly attached to this probe and removed, because an id that resolves is
    not the same as an id that fits, and this test only checks the former.

    Two others held this place and were deleted:
    `extraction_usage_leads_with_whats_new` on 2026-09-07 (both halves asserted
    rules v9 had dropped, and an empty id list was the symptom), and
    `listing_pick__calls_fetch_subscription_item_by_content_id` on 2026-09-10
    (its incident is now covered by a probe that pins a real captured id).

    The two `session_resume__*` probes guard the `resume_last_piece` tool
    description, which lives in code rather than the main_agent prompt, so no
    prompt rule exists for them to name.

    Kept as an allow-list so a *new* probe cannot join them silently.
    """
    # No main_agent rule names get_user_context: selection rides on its
    # description, and the misheard-name ask is the tool's no-match text.
    allowed = {
        "named_project__calls_get_user_context",
        "content_question__does_not_call_get_user_context",
        "misheard_project_name__asks_which_after_no_match",
        "post_save_turn__names_what_was_saved",
        "session_resume__accept_calls_tool",
        "session_resume__decline_does_not_resume",
    }
    # `load_probes` returns expanded cases: a probe with `variations` becomes
    # `<name>::<slug>` per variation, so compare the base name.
    unbacked = {
        p.name.split("::")[0] for p in load_probes() if not p.policy_ids
    } - allowed
    assert not unbacked, (
        f"probes with no policy_ids and no recorded reason: {sorted(unbacked)}. "
        f"Name the rule it guards, or add it to the allow-list saying why none exists."
    )
