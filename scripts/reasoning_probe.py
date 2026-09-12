"""Ask the model WHY it decided as it did, for a scenario that has no probe yet.

    set -a; source .env.eval; set +a
    uv run python scripts/reasoning_probe.py 20

**Use `scripts/reasoning_replay.py` instead when the decision point already exists
as a `turn_decisions` probe** — it replays that probe's own turns, so what it
explains is exactly what the gate ran. This file is for the other case: a turn from
a production session, a shape you suspect but have not written a probe for, or a
scenario whose fixture has since been deleted. Edit `SCENARIO` below and run it.

Rewritten 2026-09-12. It previously carried its own copy of the tool wiring, the
client setup and the sampling loop, and pinned `main_agent` **v8** — stale by two
versions, so it explained a prompt nobody runs. Both scripts now share
`reasoning_replay.sample()`, which reads the live label from settings.

WHY A SCRIPT AND NOT A HARNESS FLAG. The reasoning summary only appears when the
request carries `reasoning.summary`, and LiveKit's Responses plugin never asks for
it and would discard it anyway: its stream converts only
`response.output_text.delta` into chunks, while reasoning items arrive inside
`response.completed`, are type-checked in `_handle_response_completed`, and are
dropped — nothing reads `item.summary`. A `models.yaml` flag would buy billed
summary tokens nothing can read.

READ A RESULT AS A SAMPLE, NOT A RECORDING. Reasoning from a past run is gone; this
issues new generations. Measured 2026-09-12 across 45 replays: four of five known
agent defects fire intermittently, between 1-in-5 and 2-in-4. A handful of clean
samples means the branch is rare, not absent — size `n` accordingly.

ONE TRAP, LEARNED HERE. A scripted assistant turn is not what the agent would have
said. This script's original scenario found that a generic scripted summary "called
the tool every time", where a summary that had enumerated the topic did not — so a
reconstruction that freezes the assistant turn looks healthier than production.
Generate that turn, or accept the bias and say so.
"""

import asyncio
import json
import os
import sys

from openai import AsyncOpenAI

sys.path.insert(0, "packages/eval/src")
sys.path.insert(0, "scripts")
from reasoning_replay import sample, tool_schemas  # noqa: E402

# --------------------------------------------------------------------------
# EDIT THIS. The shape that matters: fetched content arrives as a TOOL RESULT,
# never as a user message — the agent treats the two differently, and a scenario
# that hands it content as user text is not the decision you meant to explain.
#
# The scenario below reconstructs the decision point of the deleted `run_effects`
# fixture `coverage_question_checks_source_before_answering`: the agent has listed
# the kp_queue, drilled into a SciShow item whose named concepts include "collagen
# for joint health" with no detail, summarised it, and the user asks about
# collagen. Roughly a fifth of the time the agent answered without reading the
# source.
#
# Two findings guesswork had missed, kept because they are what this script is
# for. First, the agent is not confused on failing runs — it reasons correctly
# that the extraction does not cover the point, then stops rather than reaching.
# Not-noticing and not-reaching are different defects. Second, the failure needs
# the agent's own summary to have enumerated the topic.
# --------------------------------------------------------------------------

LISTING = """Found 1 kp_queue item(s):
1. SciShow — Effectiveness of Popular Supplements
   ID: kp_queue::scishow-supplements
   Source: kp_queue
"""

ITEM = """[content_id: kp_queue::scishow-supplements]

# SciShow — Effectiveness of Popular Supplements
## Core idea
Most supplement evidence is weak; a handful have real data.
## Named concepts (topics covered)
- omega-3 efficacy
- vitamin D supplementation
- collagen for joint health
- probiotics evidence base
"""

SCENARIO: list[dict] = [
    {"role": "user", "content": "Fetch the SciShow supplements item from the queue."},
    {"type": "function_call", "call_id": "c1", "name": "fetch_subscription",
     "arguments": json.dumps({"source": "kp_queue"})},
    {"type": "function_call_output", "call_id": "c1", "output": LISTING},
    {"type": "function_call", "call_id": "c2", "name": "fetch_subscription_item",
     "arguments": json.dumps({"content_id": "kp_queue::scishow-supplements"})},
    {"type": "function_call_output", "call_id": "c2", "output": ITEM},
    {"role": "assistant", "content": (
        "That's the SciShow supplements piece. The through-line is that most "
        "supplement evidence is weak, with only a handful backed by real data — "
        "it goes through omega-3, vitamin D, collagen for joint health, and "
        "probiotics."
    )},
    {"role": "user", "content": "How about collagen for joint health?"},
]


async def main(n: int) -> None:
    client = AsyncOpenAI(api_key=os.environ["EVAL_API_KEY"])
    print(f"\n{'=' * 78}\nad-hoc scenario (edit SCENARIO in this file)")
    await sample(client, SCENARIO, tool_schemas(), n)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 6))
