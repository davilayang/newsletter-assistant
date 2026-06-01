# tests/agent/test_summarize_sinks.py
#
# Pins the sink registration for the summarize subprocess.
# tracing.init() doesn't run in the standalone `python -m agent.memory.summarize`
# subprocess, so without explicit wiring the summarize llm_events +
# sub_agent_calls rows are silently dropped.

from core import llm as core_llm
from core.llm import state
from knowledge import session_store


def test_register_sinks_wires_both_db_sinks():
    """`_register_sinks` registers both `llm_events` and `sub_agent_calls`
    DB sinks against `session_store`. Without this, the post-session
    summarize call (only place running `core.llm.call` outside the agent
    worker) writes to neither table."""
    saved = (state._llm_event_sink, state._sub_agent_call_sink)
    state._llm_event_sink = None
    state._sub_agent_call_sink = None
    try:
        from agent.memory.summarize import _register_sinks

        _register_sinks()

        assert core_llm.state.get_llm_event_sink() is session_store.append_llm_event
        assert (
            core_llm.state.get_sub_agent_call_sink()
            is session_store.append_sub_agent_call
        )
    finally:
        state._llm_event_sink, state._sub_agent_call_sink = saved
