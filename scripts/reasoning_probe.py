"""Ask the model WHY it routed a turn the way it did, by replaying that turn.

    set -a; source .env.eval; set +a
    uv run python scripts/reasoning_probe.py 20

Why this exists as a separate script rather than a harness flag: the reasoning
summary is only produced when the request carries `reasoning.summary`, and the
LiveKit Responses plugin never asks for it — and would drop it anyway. Its
stream converts only `response.output_text.delta` into chunks; reasoning items
arrive inside `response.completed` and are type-checked, then discarded
(`livekit/plugins/openai/responses/llm.py`). So a `models.yaml` flag would buy
billed summary tokens that nothing can read. Calling the Responses API directly
with the production prompt and the production tool schemas is the cheaper path
to the same answer.

This is a template. The scenario below reconstructs the decision point of the
run_effects fixture `coverage_question_checks_source_before_answering`: the
agent has listed the kp_queue, drilled into a SciShow item whose named concepts
include "collagen for joint health" with no detail, summarised it, and the user
asks about collagen. Roughly a fifth of the time the agent answers without
reading the source. Copy `build_input()` and point it at whatever turn you are
trying to explain.

Two things this found that guesswork had missed. First, the agent is not
confused on the failing runs — it reasons correctly that the extraction does
not cover the point, then stops rather than reaching, which is a different
defect from not noticing. Second, the failure needs the agent's own summary to
have enumerated the topic; with a generic summary in the same slot it called
the tool every time. Reconstructions that freeze the assistant turn will
therefore look healthier than production.
"""
import asyncio
import json
import os
import sys

from openai import AsyncOpenAI

sys.path.insert(0, "packages/eval/src")
from core.config_loaders import load_models  # noqa: E402
from core.prompts import get_prompt  # noqa: E402
from eval.merge_gates.turn_decisions.helpers import extract_tool_schemas  # noqa: E402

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

LISTING = """Found 1 kp_queue item(s):
1. SciShow — Effectiveness of Popular Supplements
   ID: kp_queue::scishow-supplements
   Source: kp_queue
"""

def build_input():
    """The real shape: the item arrives as a TOOL RESULT, not a user message."""
    return [
        {"role": "user", "content": "Fetch the SciShow supplements item from the queue."},
        {"type": "function_call", "call_id": "c1", "name": "fetch_subscription",
         "arguments": json.dumps({"source": "kp_queue"})},
        {"type": "function_call_output", "call_id": "c1", "output": LISTING},
        {"type": "function_call", "call_id": "c2", "name": "fetch_subscription_item",
         "arguments": json.dumps({"content_id": "kp_queue::scishow-supplements"})},
        {"type": "function_call_output", "call_id": "c2", "output": ITEM},
        {"role": "assistant", "content": "That's the SciShow supplements piece. The through-line is that most supplement evidence is weak, with only a handful backed by real data — it goes through omega-3, vitamin D, collagen for joint health, and probiotics."},
        {"role": "user", "content": "How about collagen for joint health?"},
    ]

async def main(n: int):
    from agent.tools import (
        ask_about_content,
        fetch_subscription,
        fetch_subscription_item,
        fetch_user_content,
        list_subscription_sources,
        recall,
        save_brief,
        save_note,
        start_apply_coaching,
        update_profile,
    )
    tools = [ask_about_content, fetch_subscription, fetch_subscription_item, fetch_user_content,
             list_subscription_sources, recall, save_brief, save_note, start_apply_coaching,
             update_profile]
    schemas = [
        {"type": "function", "name": s["function"]["name"],
         "description": s["function"]["description"],
         "parameters": s["function"]["parameters"]}
        for s in extract_tool_schemas(tools)
    ]
    cfg = load_models()["primary"]
    client = AsyncOpenAI(api_key=os.environ["EVAL_API_KEY"])
    system = get_prompt("main_agent", "v8")

    called = 0
    for i in range(n):
        r = await client.responses.create(
            model=cfg["model"],
            instructions=system,
            input=build_input(),
            tools=schemas,
            reasoning={"effort": cfg.get("reasoning_effort", "low"), "summary": "auto"},
            store=True,
        )
        tool_names = [o.name for o in r.output if o.type == "function_call"]
        summaries = [
            part.text for o in r.output if o.type == "reasoning"
            for part in (o.summary or [])
        ]
        said = " ".join(
            c.text for o in r.output if o.type == "message"
            for c in o.content if getattr(c, "type", "") == "output_text"
        )
        if tool_names:
            called += 1
            print(f"[{i+1}] CALLED {tool_names}")
        else:
            print(f"[{i+1}] NO TOOL — said: {said[:160]!r}")
        for s in summaries:
            print(f"      reasoning: {' '.join(s.split())[:400]}")
    print(f"\ncalled {called}/{n}")

asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 6))
