"""Probe the intent classifier's primary + fallback models to characterise
their structured-output adherence.

Mirrors production: wraps each chain entry in `with_structured_output(
IntentLabel, include_raw=True)` exactly as `core.llm.call_structured` does,
then captures the raw AIMessage content plus the parsed value and any
parsing_error per invocation.

Output:
- ai-findings/2026-05-21_intent-classifier-probe.json  — per-model counts
- ai-findings/2026-05-21_intent-classifier-probe-raw.jsonl — every sample
  (model, turn, raw_text, parsed, parsing_error_summary, category)

Throwaway diagnostic. Delete after the bug is fixed.
"""

from __future__ import annotations  # script-only; production code follows project policy

import asyncio
import json
import sys
import time

from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for sub in (
    REPO_ROOT / "packages" / "core" / "src",
    REPO_ROOT / "services" / "agent" / "src",
):
    sys.path.insert(0, str(sub))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO_ROOT / ".env")

from agent.memory.intent_classifier import INTENTS, IntentLabel  # noqa: E402
from core.llm.chains import build_intent_classifier_chain  # noqa: E402
from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402

_CLASSIFIER_INSTRUCTION = (
    "Classify the user's voice-agent turn into EXACTLY one of these intents:\n"
    "- mechanism: asking how something works / what it is\n"
    "- applicability: asking how to use / apply / try it in their own context\n"
    "- focus: asking to drill in, prioritise, or narrow scope\n"
    "- comparison: asking to compare alternatives / weigh trade-offs\n"
    "- critique: pushing back, questioning the claim, looking for weaknesses\n"
    "- connection: asking how this relates to other content / prior reading"
)


PROBE_TURNS_HEALTHY = [
    "how does this work",
    "can I try this in my own project",
    "be more specific about Zillow",
    "how does this compare to RAG",
    "what would push back on this argument",
    "does this relate to the Andrej episode",
]

PROBE_TURNS_BUG4_DRILL_DOWN = [
    "what really happened with Zillow?",
    "not just the high level — what does the podcast actually say",
    "does the podcast really mention how it happened?",
    "no, that didn't answer the question, be specific",
    "I want to know the real value points with Zillow",
]

PROBE_TURNS_BUG2_FRAGMENTS = [
    "So the foundation is actually really based on the",
    "language model that generates the chain of souls.",
    "right?",
    "That's the data point that they have.",
    "If those are not accurate, then there will be a problem.",
    "the final output.",
    "So,",
]

# Verbatim production user_text that triggered the original bare-string
# failure: session newsletter-3b538903caec turn 2 (turns.id=6186, len 95),
# 2026-05-21. Fallback model returned bare `applicability` instead of
# {"intent": "applicability"} — primary OpenAI timed out, chain fell to
# Ollama, structured-output parser rejected the bare value, RuntimeError,
# silent fallback to mechanism. Probing this exact text checks whether
# the failure still reproduces under the current chain.
PROBE_TURNS_BARESTRING_REPRO = [
    "How can small models be combined with agentic tools to overcome knowledge capacity limitations?",
]

PROBE_TURNS_EDGE = [
    "",
    "   ",
    "ok",
    "yeah",
    "hmm",
    "what?",
    "tell me more and how would I apply this",
    "I don't understand any of this, can you start over",
]

PROBE_TURNS_LONG = [
    (
        "I've been reading this article about retrieval-augmented "
        "generation and I'm trying to figure out whether the approach "
        "they describe would work for our use case where we have "
        "long-form podcasts that we want to query semantically. The "
        "author mentions Anthropic's contextual retrieval briefly but "
        "doesn't go into much depth — what do you think the trade-offs "
        "are if I tried to adapt this to a different domain?"
    ),
    (
        "Earlier you said something about the master loop coordinating "
        "subagents — can you reconcile that with the way the paper "
        "talks about agentic orchestration? It feels like there's a "
        "tension between the two views and I'd like to understand "
        "which one is more defensible."
    ),
]

PROBE_TURNS = [
    *[("healthy", t) for t in PROBE_TURNS_HEALTHY],
    *[("bug4_drilldown", t) for t in PROBE_TURNS_BUG4_DRILL_DOWN],
    *[("bug2_fragments", t) for t in PROBE_TURNS_BUG2_FRAGMENTS],
    *[("barestring_repro", t) for t in PROBE_TURNS_BARESTRING_REPRO],
    *[("edge", t) for t in PROBE_TURNS_EDGE],
    *[("long", t) for t in PROBE_TURNS_LONG],
]


def _categorise_text(text: str) -> tuple[str, str | None]:
    s = (text or "").strip()
    if not s:
        return ("garbage", None)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict) and obj.get("intent") in INTENTS:
            return ("ok", obj["intent"])
    except json.JSONDecodeError:
        pass
    if s in INTENTS:
        return ("bare-valid", s)
    normalised = s.strip().rstrip(".!?,'\"").lower()
    if normalised in INTENTS:
        return ("near-miss", normalised)
    low = s.lower()
    for intent in INTENTS:
        if intent in low:
            return ("embedded", intent)
    return ("garbage", None)


def categorise(raw: str, parsed: object, parsing_error: object) -> tuple[str, str | None]:
    """Categorise a probe result. Returns (category, normalised_value).

    When `with_structured_output(...)`'s json-mode parser fails, langchain
    stores the model's raw text inside the ValidationError as `input_value`,
    not on the AIMessage.content. We pull it from there."""
    if parsed is not None and getattr(parsed, "intent", None) in INTENTS:
        return ("ok", parsed.intent)
    raw_cat = _categorise_text(raw)
    if raw_cat[0] != "garbage":
        return raw_cat
    perr = parsing_error if isinstance(parsing_error, str) else None
    if perr:
        # Extract the input_value=... payload from the ValidationError str.
        # Format: "...[type=json_invalid, input_value='applicability', input_type=str]..."
        marker = "input_value="
        idx = perr.find(marker)
        if idx != -1:
            tail = perr[idx + len(marker):]
            if tail.startswith("'") or tail.startswith('"'):
                quote = tail[0]
                end = tail.find(quote, 1)
                if end != -1:
                    return _categorise_text(tail[1:end])
    return ("garbage", None)


async def probe_one(entry, messages: list, timeout: float) -> dict:
    """Single invocation. Captures raw + parsed + parsing_error."""
    runnable = entry.model.with_structured_output(IntentLabel, include_raw=True)
    t0 = time.perf_counter()
    try:
        out = await asyncio.wait_for(runnable.ainvoke(messages), timeout=timeout)
    except asyncio.TimeoutError:
        return {
            "raw": "",
            "parsed": None,
            "parsing_error": "asyncio.TimeoutError",
            "latency_ms": (time.perf_counter() - t0) * 1000,
            "error": "timeout",
        }
    except Exception as exc:
        return {
            "raw": "",
            "parsed": None,
            "parsing_error": f"{type(exc).__name__}: {exc}",
            "latency_ms": (time.perf_counter() - t0) * 1000,
            "error": str(exc),
        }
    latency_ms = (time.perf_counter() - t0) * 1000
    raw_msg = out.get("raw")
    raw_text = ""
    if raw_msg is not None:
        c = raw_msg.content
        raw_text = c if isinstance(c, str) else str(c)
    parsed = out.get("parsed")
    perr = out.get("parsing_error")
    return {
        "raw": raw_text,
        "parsed": parsed.intent if parsed is not None else None,
        "parsing_error": f"{type(perr).__name__}: {perr}" if perr is not None else None,
        "latency_ms": latency_ms,
        "error": None,
    }


async def probe_model(entry, n_per_turn: int) -> list[dict]:
    rows: list[dict] = []
    messages_template = [SystemMessage(content=_CLASSIFIER_INSTRUCTION)]
    for group, turn in PROBE_TURNS:
        messages = messages_template + [HumanMessage(content=turn)]
        for rep in range(n_per_turn):
            result = await probe_one(entry, messages, timeout=entry.attempt_timeout)
            cat, normalised = categorise(
                result["raw"], result["parsed"], result.get("parsing_error")
            )
            if result["parsed"] is not None:
                cat, normalised = ("ok", result["parsed"])
            rows.append({
                "model": entry.label,
                "group": group,
                "turn": turn,
                "rep": rep,
                "category": cat,
                "normalised": normalised,
                **result,
            })
            raw_preview = (result["raw"] or "")[:80]
            print(
                f"  [{entry.label}] {group:18} rep={rep} "
                f"cat={cat:10} raw={raw_preview!r}",
                flush=True,
            )
    return rows


async def main(n_per_turn: int = 5) -> None:
    chain = build_intent_classifier_chain()
    print(f"Chain entries: {[e.label for e in chain]}", flush=True)

    out_dir = REPO_ROOT / "ai-findings"
    out_dir.mkdir(exist_ok=True)
    raw_path = out_dir / "2026-05-21_intent-classifier-probe-raw.jsonl"
    summary_path = out_dir / "2026-05-21_intent-classifier-probe.json"

    all_rows: list[dict] = []
    per_model_counts: dict[str, dict[str, int]] = {}

    for entry in chain:
        print(f"\n=== Probing {entry.label} ===", flush=True)
        rows = await probe_model(entry, n_per_turn=n_per_turn)
        all_rows.extend(rows)
        counts: Counter[str] = Counter(r["category"] for r in rows)
        per_model_counts[entry.label] = dict(counts)

    with raw_path.open("w") as f:
        for row in all_rows:
            f.write(json.dumps(row, default=str) + "\n")

    summary = {
        "n_per_turn": n_per_turn,
        "total_turns": len(PROBE_TURNS),
        "total_calls": len(all_rows),
        "per_model": per_model_counts,
    }
    summary_path.write_text(json.dumps(summary, indent=2))
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, indent=2))
    print(f"\nRaw samples: {raw_path}")
    print(f"Summary:     {summary_path}")


if __name__ == "__main__":
    asyncio.run(main(n_per_turn=int(sys.argv[1]) if len(sys.argv) > 1 else 5))
