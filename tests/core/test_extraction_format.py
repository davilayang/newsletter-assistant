"""The `[content_id: …] + <extraction>` join has one writer.

Production stamps it in `agent.tools._common`; the eval fixtures need the same
bytes, and eval cannot import the agent package (that direction is a dependency
cycle). Both sides call this instead, so a fixture cannot feed the model a shape
production never emits.
"""

from core.extraction_format import format_tool_result, wrap_extraction


def test_wrap_extraction_marks_the_untrusted_boundary():
    assert (
        wrap_extraction("Core idea: x") == "<extraction>\nCore idea: x\n</extraction>"
    )


def test_format_tool_result_matches_what_production_returns():
    """Byte-identical to `_common.open_precomputed_extraction`'s return."""
    assert format_tool_result("kp_queue::abc", "Core idea: x") == (
        "[content_id: kp_queue::abc]\n\n<extraction>\nCore idea: x\n</extraction>"
    )
