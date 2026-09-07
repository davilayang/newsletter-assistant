"""Every scripted fetch result must be a shape production actually emits.

`agent.tools._common.extract_content` returns exactly two shapes, both prefixed
`[content_id: <id>]`:

* the narrative path — the rendered narrative inside `<extraction>` tags;
* the raw-content fallback — the fetched body inside `<untrusted_content>`
  tags, taken on three branches (content under `MIN_EXTRACTION_CHARS`, the
  extraction service unavailable, and no usable narrative in its reply).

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
_PRODUCTION_SHAPE = re.compile(
    r"\[content_id: [^\]]+\]\s*" r"<(extraction|untrusted_content)>.*</\1>\s*\Z",
    re.DOTALL,
)


def test_every_fetch_result_carries_a_production_wrapper():
    offenders = [
        f"{probe.name}: {(turn.content or '')[:120]!r}"
        for probe in load_probes()
        for turn in probe.turns
        if turn.role == "tool"
        and turn.tool_call_name in _FETCH_TOOLS
        and not _PRODUCTION_SHAPE.search(turn.content or "")
    ]
    assert not offenders, (
        "fetch results not on either production shape "
        "([content_id: …] + <extraction> or <untrusted_content>):\n  "
        + "\n  ".join(offenders)
    )
