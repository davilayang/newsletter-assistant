"""A precomputed extraction must still open the content for the session.

`fetch_subscription_item` and `fetch_user_content` normally route through
`extract_content`, the only place that prepends the `[content_id: ...]` header
and calls `set_active_content_id`. When a handler supplies a precomputed
extraction — today only `kp_queue`, which surfaces knowledge-pipeline's own
three-call output — both tools returned that markdown directly and skipped both.

Measured in production: all four `start_apply_coaching` calls ever made returned
"No content is open yet", because that tool reads `get_active_content_id`. Items
from the kp_queue subscription are 165 of the 200 `fetch_subscription_item`
calls on record, so the apply ramp was dead for the majority of content.
"""


from agent.tools._common import get_active_content_id, open_precomputed_extraction


def test_the_result_carries_the_content_id_header_the_docstrings_promise():
    out = open_precomputed_extraction("kp_queue::abc", "Core idea: retrieval design.")
    assert "[content_id: kp_queue::abc]" in out
    assert "Core idea: retrieval design." in out


def test_the_content_is_open_for_the_session_afterwards(monkeypatch):
    from agent import tracing

    monkeypatch.setattr(tracing, "_session_id", "sess-1", raising=False)
    open_precomputed_extraction("kp_queue::abc", "Core idea: retrieval design.")
    assert get_active_content_id("sess-1") == "kp_queue::abc"
