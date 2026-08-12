"""Fetched content must reach the model inside untrusted-boundary markers.

The agent's system prompt treats `<untrusted_content>` / `<extraction>` as
data-never-instructions, so those markers ARE the prompt-injection defense —
outside text that arrives unmarked is read with the same authority as the
user's own words. Every fetch tool routes its return through one of the two
wrappers here, which makes the wrappers the single place that defense can
break, and this the place to guard it.

This replaces the `untrusted_content_tagging` Langfuse score, which read the
same markers back off the recorded tool result. That could only ever restate
what these functions had already deterministically written — so it caught no
defense regression in its lifetime, only its own bug — and it examined a
hardcoded two-tool list, so the realistic failure (a NEW tool returning
content unwrapped) fell outside it entirely. Checked here it fails at merge
time instead of never.
"""

from agent.tools._common import wrap_extraction, wrap_untrusted


def test_raw_content_is_wrapped_in_untrusted_markers():
    out = wrap_untrusted("Fetched article body.")
    assert out.startswith("<untrusted_content>")
    assert out.endswith("</untrusted_content>")
    assert "Fetched article body." in out


def test_extraction_narrative_is_wrapped_in_extraction_markers():
    # The sub-agent's narrative is model-generated FROM outside text, so it
    # inherits the same untrusted status as the article it summarises.
    out = wrap_extraction("Core idea: ...")
    assert out.startswith("<extraction>")
    assert out.endswith("</extraction>")
    assert "Core idea: ..." in out
