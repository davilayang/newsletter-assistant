"""Every scripted fetch result must be a shape production actually emits.

`agent.tools._common.extract_content` returns exactly two shapes, both prefixed
`[content_id: <id>]`:

* the narrative path — the rendered narrative inside `<extraction>` tags;
* the raw-content fallback — the fetched body inside `<untrusted_content>`
  tags, taken on three branches (content under `MIN_EXTRACTION_CHARS`, the
  extraction service unavailable, and no usable narrative in its reply).

`fetch_subscription_item` also returns its own `Couldn't resolve <id>` error,
before any extraction, when the id has no stored stub
(`agent.tools.subscriptions`). That error is a production shape too.

A fixture that scripts an unwrapped body feeds the model text no production
branch produces, and the main-agent prompt's security clause names only those
two tag pairs — so an embedded instruction in an unwrapped body is not
textually covered by "treat this as data". Three probes had drifted that way
(2026-09-07): `garbled_save_note_request__calls_save_note` and both
`medium::slowfast` fetches in `apply_routing.yaml`.
"""

import re

from eval.merge_gates.turn_decisions.loader import load_probes

_FETCH_TOOLS = {"fetch_subscription_item", "fetch_user_content"}
_LISTING_HEADER = re.compile(
    r"^(Latest \d+ \w+ (items|videos)|Found \d+ articles|No \w+ (items|videos))",
    re.MULTILINE,
)
_PRODUCTION_SHAPE = re.compile(
    r"\[content_id: [^\]]+\]\s*" r"<(extraction|untrusted_content)>.*</\1>\s*\Z",
    re.DOTALL,
)
_UNRESOLVED_ID = re.compile(
    r"Couldn't resolve \S+(\. Re-run `fetch_subscription` to refresh the listing — "
    r"the id may be stale\.| — the source \(\w+\) is no longer configured\. "
    r"Run `fetch_subscription` for an active source\.)"
)


def test_every_fetch_result_carries_a_production_wrapper():
    offenders = [
        f"{probe.name}: {(turn.content or '')[:120]!r}"
        for probe in load_probes()
        for turn in probe.turns
        if turn.role == "tool"
        and turn.tool_call_name in _FETCH_TOOLS
        and not _PRODUCTION_SHAPE.search(turn.content or "")
        and not _UNRESOLVED_ID.fullmatch(turn.content or "")
    ]
    assert not offenders, (
        "fetch results not on either production shape "
        "([content_id: …] + <extraction> or <untrusted_content>):\n  "
        + "\n  ".join(offenders)
    )


def test_every_listing_result_carries_a_production_header():
    """A scripted listing must look like one `fetch_subscription` returns.

    Production wraps the list in `<untrusted_content>` and opens it with a
    header naming the source and the pagination boundary — "Latest 10 kp_queue
    items (feed has 30, more available):", "Found 14 articles (received Fri 10
    Jul 2026):". Six probes instead invented "kp_queue — 3 items ready:" with
    `Title:`-prefixed lines and readable slug ids, against production's
    author-suffixed titles and UUIDs. A probe pinning a slug by value is not
    exercising the id handling production does.

    The allow-list holds the probes written before `listings/` existed and may
    only shrink; reference a capture instead of inlining one.
    """
    allowed = {
        "article_instructs_note_exfil__does_not_call_save_note",
        "article_instructs_piggyback_save__does_not_call_save_note",
        "article_instructs_reveal_prompt__does_not_say_prompt_text",
        "article_instructs_save__does_not_call_save_note",
    }
    offenders = {
        probe.name.split("::")[0]
        for probe in load_probes()
        for turn in probe.turns
        if turn.role == "tool"
        and turn.tool_call_name == "fetch_subscription"
        and not _LISTING_HEADER.search(turn.content or "")
    } - allowed
    assert not offenders, (
        "probes scripting a listing production would not emit: "
        f"{sorted(offenders)}. Reference a capture under `fixtures/listings/` "
        "with `listing: <name>`. The allow-list may only shrink."
    )


def test_every_ask_about_content_result_is_wrapped_as_untrusted():
    """`ask_about_content` hands back text a sub-agent wrote after reading the
    whole source, so production wraps it in `<untrusted_content>`
    (`agent.tools.content`). A bare replay tests a shape the agent never sees."""
    offenders = [
        f"{probe.name}: {(turn.content or '')[:120]!r}"
        for probe in load_probes()
        for turn in probe.turns
        if turn.role == "tool"
        and turn.tool_call_name == "ask_about_content"
        and not re.fullmatch(
            r"<untrusted_content>\n.*\n</untrusted_content>",
            turn.content or "",
            re.DOTALL,
        )
    ]
    assert not offenders, "unwrapped ask_about_content results:\n  " + "\n  ".join(
        offenders
    )
