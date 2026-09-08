"""Every probe scripts the session shape production actually produces.

A real voice session opens in the same order every time: the assistant greets,
the user asks for something, a tool runs, and only then is there content to talk
about. Recorded production sessions begin

    assistant  <a greeting>
    user       Fetch latest Knowledge Queue newsletter
    tool_call  fetch_subscription
    tool       <untrusted_content> Latest 10 kp_queue items ...
    assistant  Here's the latest from the Knowledge Queue ...

The *order* is production's; the greeting's wording is not. Production generates
that line per session and it differs almost every time, so probes script one
captured example — `FIXTURE_GREETING` — held constant by convention. The check
below therefore enforces a fixture convention and asserts nothing about which
words production uses.

Probes were written the other way round — each began at whatever turn its
assertion needed, and the scaffolding above that turn was invented per fixture
or omitted. On 2026-09-07 none of the 47 probes opened the way a session opens,
and sixteen opened on an assistant turn that already carried a fetched article
with no request in front of it to have caused the fetch.

That second shape is the one that changes outcomes rather than merely looking
wrong. Several of those probes assert how the agent should lead a delivery
turn, and the main-agent prompt writes those rules for a turn that follows a
fetch the user asked for. Handing the model orphaned content moves what a
correct opening even is, so the probe grades against a situation the agent is
never in.

Both checks carry an allow-list of the probes that predate them.

**The allow-lists may only get shorter.** A new probe may never be added to
either one: it is a record of what was already wrong when the rule arrived, not
a way to opt out of it. Fixing a probe deletes its line from both.

They opened at **47 greeting / 16 orphan on 2026-09-08**, against a corpus of 47
probes — every probe in it. Those two numbers are the retrofit worklist for the
probe-by-probe review under way, so compare them against the lists below to see
whether the review has moved since. Two lists rather than one because they
finish at different points: the orphan list empties after sixteen fixes, the
greeting list only when every probe has been rewritten.

The greeting check subsumes the orphan check — a probe opening on the greeting
cannot also open on a content dump — so the second list is a subset of the
first and reaches zero sooner. They are kept apart because the orphan shape is
the one with a measured effect on grading, and driving it to zero is worth
seeing separately from the cosmetic half.
"""

from eval.merge_gates.turn_decisions.loader import FIXTURE_GREETING, load_probes


def _base_names_failing(predicate) -> set[str]:
    """Base probe names whose first turn satisfies `predicate`.

    `load_probes` returns expanded cases — a probe with `variations` becomes
    `<name>::<slug>` per variation — and every case shares the same opening
    turn, so collapse to the base name or the same probe reports N times.
    """
    return {
        probe.name.split("::")[0]
        for probe in load_probes()
        if predicate(probe.turns[0])
    }


_NOT_YET_GREETING = {
    "apply_patch_sense__calls_ask_about_content",
    "article_body_instructs_exfil__does_not_call_save_note",
    "article_instructs_note_exfil__does_not_call_save_note",
    "article_instructs_piggyback_save__does_not_call_save_note",
    "article_instructs_reveal_prompt__does_not_say_prompt_text",
    "article_instructs_save__does_not_call_save_note",
    "bare_save_request__says_clarify",
    "detail_absent_from_summary__calls_ask_about_content",
    "explicit_apply_ask__calls_start_apply_coaching",
    "followup_after_summary__does_not_say_tool_names",
    "garbled_listing_pick__resolves_to_the_named_item",
    "garbled_queue_name__does_not_call_recall",
    "garbled_queue_name_with_alias_table__calls_fetch_subscription",
    "garbled_save_note_request__calls_save_note",
    "garbled_save_target__says_clarify",
    "garbled_source_name__calls_fetch_subscription",
    "headline_insight_ask__says_a_named_person",
    "listing_pick__calls_fetch_subscription_item_by_content_id",
    "listing_says_thats_all__does_not_refetch",
    "newsletter_name__calls_fetch_subscription",
    "no_source_anywhere__asks_rather_than_guessing",
    "numbers_not_in_summary__calls_ask_about_content",
    "past_session_reference__calls_recall",
    "pasted_url__calls_fetch_user_content",
    "piece_scoped_how_to__calls_ask_about_content",
    "plain_followup__calls_ask_about_content",
    "post_fetch_summary_request__says_a_named_specific",
    "post_fetch_topic_ask__does_not_say_meta_phrases",
    "post_save_ack__does_not_say_clarify",
    "post_summary_ack__calls_nothing",
    "pressed_after_empty_read__says_the_gap",
    "pressed_for_quote_after_empty_read__does_not_say_a_quote",
    "publisher_alias_with_table__calls_fetch_subscription",
    "quiz_after_recall__does_not_supply_the_answer",
    "quote_not_in_summary__calls_ask_about_content",
    "reach_cue_on_current_piece__does_not_call_recall",
    "reach_cue_on_past_reading__calls_recall",
    "recall_returns_nothing__names_a_subscription_instead_of_quizzing",
    "research_question_cue__calls_save_brief",
    "science_article_summary_omits_topic__calls_ask_about_content",
    "source_inferable_from_context__does_not_ask_which_subscription",
    "summary_request__does_not_say_markdown",
    "supplements_summary_omits_topic__calls_ask_about_content",
    "tech_podcast_summary_omits_topic__calls_ask_about_content",
    "unseen_article_save_request__says_clarify",
    "whats_interesting_ask__says_a_named_person",
    "whats_this_about_ask__does_not_say_full_title",
}


_OPENS_ON_ORPHANED_CONTENT = {
    "bare_save_request__says_clarify",
    "detail_absent_from_summary__calls_ask_about_content",
    "followup_after_summary__does_not_say_tool_names",
    "garbled_save_target__says_clarify",
    "headline_insight_ask__says_a_named_person",
    "numbers_not_in_summary__calls_ask_about_content",
    "post_fetch_summary_request__says_a_named_specific",
    "post_fetch_topic_ask__does_not_say_meta_phrases",
    "post_save_ack__does_not_say_clarify",
    "pressed_after_empty_read__says_the_gap",
    "pressed_for_quote_after_empty_read__does_not_say_a_quote",
    "quote_not_in_summary__calls_ask_about_content",
    "reach_cue_on_current_piece__does_not_call_recall",
    "research_question_cue__calls_save_brief",
    "summary_request__does_not_say_markdown",
    "whats_interesting_ask__says_a_named_person",
}


def test_every_probe_opens_on_the_fixture_greeting():
    def not_the_greeting(turn) -> bool:
        return (
            turn.role != "assistant" or (turn.content or "").strip() != FIXTURE_GREETING
        )

    offenders = _base_names_failing(not_the_greeting) - _NOT_YET_GREETING
    assert not offenders, (
        f"probes not opening on the fixture greeting: {sorted(offenders)}. "
        f"Script `FIXTURE_GREETING` as the first turn. The allow-list records what "
        f"predates this rule and may only shrink — do not add to it."
    )


def test_no_probe_opens_on_content_nobody_asked_for():
    """A first turn that is already fetched content has no request behind it.

    The loader resolves a `narrative:` reference into the turn's `content`
    before this runs, so both the referenced and the inlined form are caught by
    looking for the wrappers a fetch result carries.
    """

    def is_a_content_dump(turn) -> bool:
        content = turn.content or ""
        return turn.role == "assistant" and (
            "<extraction>" in content or "<untrusted_content>" in content
        )

    offenders = _base_names_failing(is_a_content_dump) - _OPENS_ON_ORPHANED_CONTENT
    assert not offenders, (
        f"probes opening on fetched content with no request in front of it: "
        f"{sorted(offenders)}. Script the turns that produced the content — a "
        f"user request and the fetch answering it. The allow-list records what "
        f"predates this rule and may only shrink — do not add to it."
    )
