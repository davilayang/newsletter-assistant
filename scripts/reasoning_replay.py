"""Replay a turn_decisions probe and ask the model WHY it decided as it did.

    set -a; source .env.eval; set +a
    uv run python scripts/reasoning_replay.py 6 save_cue__opens_the_note_door

Generalises `scripts/reasoning_probe.py`, which hardcodes one scenario in its
`build_input()` and pins `main_agent` v8. This builds the input from a probe's own
scripted turns and reads the live prompt label, so what it replays is what the gate
ran.

WHY A SEPARATE SCRIPT RATHER THAN A HARNESS FLAG. The reasoning summary only
appears when the request carries `reasoning.summary`, and LiveKit's Responses
plugin never asks for it and would discard it anyway: its stream converts only
`response.output_text.delta` into chunks, while reasoning items arrive inside
`response.completed`, get type-checked in `_handle_response_completed`, and are
dropped — nothing reads `item.summary`. A `models.yaml` flag would buy billed
summary tokens nothing can read.

READ A RESULT AS A SAMPLE, NOT A RECORDING. The reasoning from a past gate run is
gone. This issues NEW generations, so an intermittent failure needs enough samples
for the failing branch to appear — and a run where every sample passes says the
failure is rare, not absent.

One further trap, inherited from the probe corpus: a scripted assistant turn is
not what the agent would have said. `reasoning_probe.py` found that a generic
scripted summary "called the tool every time — so reconstructions that freeze the
assistant turn look healthier than production". Replays of probes whose scripted
delivery is thin (most of them) are biased toward the healthy branch.
"""

import asyncio
import os
import sys

from openai import AsyncOpenAI

sys.path.insert(0, "packages/eval/src")
from core.config import settings  # noqa: E402
from core.config_loaders import load_models  # noqa: E402
from core.prompts import get_prompt  # noqa: E402
from eval.merge_gates.turn_decisions.helpers import extract_tool_schemas  # noqa: E402
from eval.merge_gates.turn_decisions.loader import load_probes  # noqa: E402


def to_responses_input(probe) -> list[dict]:
    """A probe's scripted turns as Responses API input items.

    Tool results become `function_call_output` keyed to the preceding
    `function_call`'s id — the shape production sends, and the shape the probe's
    own runner builds. The loader has already resolved `narrative:` / `listing:`
    references into the turn's content, so nothing here reads the filesystem.
    """
    items: list[dict] = []
    call_id = 0
    pending: list[str] = []
    for turn in probe.turns:
        if turn.role == "user":
            items.append({"role": "user", "content": turn.content})
        elif turn.role == "assistant":
            if turn.tool_calls:
                for tc in turn.tool_calls:
                    call_id += 1
                    cid = f"c{call_id}"
                    pending.append(cid)
                    items.append({
                        "type": "function_call", "call_id": cid,
                        "name": tc.name, "arguments": tc.arguments,
                    })
            elif turn.content:
                items.append({"role": "assistant", "content": turn.content})
        elif turn.role == "tool":
            cid = pending.pop(0) if pending else f"c{call_id}"
            items.append({
                "type": "function_call_output", "call_id": cid,
                "output": turn.content or "",
            })
    return items


def tool_schemas() -> list[dict]:
    """Production's tools, in the Responses API's flat schema shape.

    Shared with `scripts/reasoning_probe.py`: both scripts must hand the model the
    same tools production does, or the decision being explained is not the
    decision that happened.
    """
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
    tools = [ask_about_content, fetch_subscription, fetch_subscription_item,
             fetch_user_content, list_subscription_sources, recall, save_brief,
             save_note, start_apply_coaching, update_profile]
    return [
        {"type": "function", "name": s["function"]["name"],
         "description": s["function"]["description"],
         "parameters": s["function"]["parameters"]}
        for s in extract_tool_schemas(tools)
    ]


async def sample(client, items: list[dict], schemas: list[dict], n: int) -> None:
    """Issue `n` generations against one input and print calls + reasoning.

    Reads the LIVE prompt label and the live model config, so what it replays is
    what the gate ran. Requests `summary: "auto"`, which is the whole point: the
    voice path never asks for it and discards it if it arrives.
    """
    cfg = load_models()["primary"]
    label = settings.main_agent_prompt_label
    system = get_prompt("main_agent", label)
    print(f"  prompt={label} model={cfg['model']} "
          f"effort={cfg.get('reasoning_effort', 'low')} samples={n}")
    print(f"  last input turn: {str(items[-1].get('content'))[:90]!r}\n")
    for i in range(n):
        r = await client.responses.create(
            model=cfg["model"], instructions=system, input=items, tools=schemas,
            reasoning={"effort": cfg.get("reasoning_effort", "low"),
                       "summary": "auto"},
            store=True,
        )
        calls = [(o.name, o.arguments) for o in r.output if o.type == "function_call"]
        said = " ".join(
            c.text for o in r.output if o.type == "message"
            for c in o.content if getattr(c, "type", "") == "output_text"
        )
        summaries = [part.text for o in r.output if o.type == "reasoning"
                     for part in (o.summary or [])]
        print(f"[{i + 1}] " + (f"CALLED {[c[0] for c in calls]}" if calls else "NO TOOL"))
        for nm, args in calls:
            print(f"      args: {' '.join(str(args).split())[:180]}")
        if said:
            print(f"      said: {' '.join(said.split())[:180]!r}")
        for s in summaries:
            print(f"      REASONING: {' '.join(s.split())[:600]}")


async def main(n: int, name_filter: str) -> None:
    schemas = tool_schemas()
    client = AsyncOpenAI(api_key=os.environ["EVAL_API_KEY"])

    probes = [p for p in load_probes() if name_filter in p.name]
    if not probes:
        raise SystemExit(f"no probe matching {name_filter!r}")

    for probe in probes:
        print(f"\n{'=' * 78}\n{probe.name}")
        print(f"  expects tools={probe.expected_tools} forbidden={probe.forbidden_tools}")
        await sample(client, to_responses_input(probe), schemas, n)


if __name__ == "__main__":
    asyncio.run(main(
        int(sys.argv[1]) if len(sys.argv) > 1 else 4,
        sys.argv[2] if len(sys.argv) > 2 else "",
    ))
