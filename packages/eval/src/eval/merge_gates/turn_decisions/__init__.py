"""LLM-probe evals — YAML-driven probes that exercise the agent's tool
schemas + system prompt via a direct OpenAI SDK call (no LiveKit boot, no
tool execution, no DB writes).

Tests tool SELECTION + response text + LLM-judge yes/no rubrics. A step
that follows a tool result is scripted as that result in the history, so a
chain is checked one decision at a time. DB writes belong in unit tests on the
tool path.

Public surface:

    from eval.merge_gates.turn_decisions import (
        load_probes,
        run_turn_decisions,
        run_turn_decisions_test,
        extract_tool_schemas,
    )

Wired into pytest via the shim at ``tests/agent/test_turn_decisions.py``. YAML
fixtures live in ``packages/eval/src/eval/merge_gates/turn_decisions/fixtures/``.
"""

from eval.merge_gates.turn_decisions.helpers import (
    LlmProbeResponse,
    ToolCall,
    extract_tool_schemas,
    run_turn_decisions,
)
from eval.merge_gates.turn_decisions.loader import Probe, load_probes, probe_ids
from eval.merge_gates.turn_decisions.runner import run_turn_decisions_test

__all__ = [
    "LlmProbeResponse",
    "Probe",
    "ToolCall",
    "extract_tool_schemas",
    "load_probes",
    "probe_ids",
    "run_turn_decisions",
    "run_turn_decisions_test",
]
