"""LLM-probe evals — YAML-driven probes that exercise the agent's tool
schemas + system prompt via a direct OpenAI SDK call (no LiveKit boot, no
tool execution, no DB writes).

Tests tool SELECTION + response text + LLM-judge yes/no rubrics. For
assertions that require the real agent to boot — tool execution, DB
writes, latency, turn shape, session lifecycle — use ``eval.merge_gates.agent_session``
instead.

Public surface:

    from eval.merge_gates.llm_probe import (
        load_probes,
        run_llm_probe,
        run_llm_probe_test,
        extract_tool_schemas,
    )

Wired into pytest via the shim at ``tests/agent/test_llm_probes.py``. YAML
fixtures live in ``packages/eval/src/eval/merge_gates/llm_probe/fixtures/``.
"""

from eval.merge_gates.llm_probe.helpers import (
    LlmProbeResponse,
    ToolCall,
    extract_tool_schemas,
    run_llm_probe,
)
from eval.merge_gates.llm_probe.loader import load_probes, probe_ids
from eval.merge_gates.llm_probe.runner import run_llm_probe_test

__all__ = [
    "LlmProbeResponse",
    "ToolCall",
    "extract_tool_schemas",
    "load_probes",
    "probe_ids",
    "run_llm_probe",
    "run_llm_probe_test",
]
