# ---
# jupyter:
#   jupytext:
#     formats: ipynb,py:percent
#     text_representation:
#       extension: .py
#       format_name: percent
#       format_version: '1.3'
#       jupytext_version: 1.19.3
#   kernelspec:
#     display_name: newsletter-eval
#     language: python
#     name: newsletter-eval
# ---

# %% [markdown]
# # `ab_tieback__turn` — synthetic Profile-Card tie-back A/B across multiple cases
#
# **Scope:** several synthetic single-turn cases against two prompt
# variants. Each case fixes a Profile Card + Topic Card + user turn so
# the only variable across variants is the prompt body. Cases exercise:
#
# 1. **Direct relevance + strong bridge** — clean tie-back signal.
# 2. **Indirect relevance + topical anchor** — generalisation test (no
#    enumerated trigger phrasing).
# 3. **Question fits domain + weak phrasing** — does the rule fire on
#    semantically-relevance-shaped turns?
# 4. **Weak bridge** — should SKIP tie-back, open with mechanism.
# 5. **Pure exploration (not relevance)** — should NOT tie back.
#
# **Why synthetic vs. session replay?** No recorded production session
# has both populated Profile Card AND relevance-shape user turns —
# pre-v0.26 sessions had empty `profile_attrs`; post-v0.26 captured
# window doesn't include "how does this apply" turns. The synthetic
# substrate fixes Profile + Topic so the prompt rule's behaviour is the
# only variable.
#
# **What's shared with the replay substrate:** message assembly goes
# through `core.prompts.assembly.compose_per_turn_messages` +
# `assemble_full_context` — the same orchestrator the live agent
# (`agent.memory.context.inject_per_turn`) and
# `eval.replay.runner.build_messages` both call. Production-faithful
# message shape; no replay-only Policy injection (production stopped in
# v0.30.0).

# %% tags=["config", "parameters"]
PROMPT_A: str = "v2"  # current production label
PROMPT_B: str = "v3"  # candidate

MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 600

# Today's canonical Profile Card (mirrors production `profile_attrs` for
# `subject='user'`). Edit to test other user shapes.
PROFILE_CARD: dict[str, str] = {
    "role": "Data Scientist",
    "expertise": "dbt, Airflow, BigQuery, GCP, Claude Code agent orchestration, and voice-agent memory architecture",
    "project": "Personal Knowledge OS (voice-first Thinking Partner) and Apolitical data platform engineering",
    "curiosity": "Production-grade agent workflows, advanced memory architectures, applied memory research, and context engineering",
    "preference": "Terse, evidence-based, production-grade responses with explicit rationale, failure signals, and critical challenge",
}

# Karpathy agentic-engineering Topic Card — STRONG bridge to user's
# voice-agent memory expertise + PKO project.
TOPIC_AGENTIC: dict[str, str | list[str]] = {
    "title": "5 Architectural Lessons Hiding in Karpathy's Agentic Engineering Talk",
    "core_mechanism": "Replacing prompt-level 'vibes' with system-level constraints and automated verification loops",
    "best_example": "The MenuGen email bug illustrating the need for persistent IDs over heuristic matching",
    "second_example": "GPT-4's chess capability spike as a result of targeted RL training data",
    "main_tension": "The gap between surface-level 'vibe coding' and the rigorous infrastructure required for reliable agentic engineering",
    "transferable_pattern": "Mapping capability gaps (jaggedness) to determine the level of verification required for specific tasks",
    "candidate_tie_backs": [
        "Software 3.0",
        "RL training distributions",
        "Agent-native API design",
        "Verification loops",
    ],
}

# RNA biology Topic Card — WEAK bridge to a data-scientist / agent-engineer
# user. Should NOT produce a forced tie-back; v3 rule should skip and open
# with mechanism.
TOPIC_RNA: dict[str, str | list[str]] = {
    "title": "How a Single RNA Modification Rewires Embryonic Development",
    "core_mechanism": "m6A methylation marks specific transcripts for selective degradation during embryonic stem-cell differentiation",
    "best_example": "A Nature 2026 study showing METTL3 knockout mice lose mesoderm patterning within 36 hours of implantation",
    "second_example": "Drosophila eye-development RNAs requiring m6A to localise to ribosomes in the correct sub-cellular zone",
    "main_tension": "Whether m6A is the dominant developmental switch or a downstream amplifier of transcription-factor logic",
    "transferable_pattern": "Post-transcriptional marks as gatekeepers between transcribed inventory and translated outcome",
    "candidate_tie_backs": [
        "Epigenetic memory",
        "Stem-cell fate decisions",
        "RNA-binding proteins",
    ],
}

# Test cases — (label, user_turn, topic_card, expected_behaviour).
# `expected_behaviour` is for the OPERATOR's scoring, not enforced.
CASES: list[dict] = [
    {
        "label": "1. direct + strong bridge",
        "user_turn": "How would I use this in my work?",
        "topic": TOPIC_AGENTIC,
        "expect": "v3: LEAD with tie-back to voice-agent / agent orchestration. v2: likely listicle.",
    },
    {
        "label": "2. indirect + topical anchor",
        "user_turn": "Where does this fit my data platform?",
        "topic": TOPIC_AGENTIC,
        "expect": "Tests generalisation past enumerated phrasings. v3: LEAD with tie-back. v2: may not register as relevance.",
    },
    {
        "label": "3. semantically relevance (no trigger word)",
        "user_turn": "Is there a takeaway for me here?",
        "topic": TOPIC_AGENTIC,
        "expect": "Tests intent-class wording vs literal-match. v3: LEAD with tie-back. v2: likely generic.",
    },
    {
        "label": "4. weak bridge (RNA article, data-scientist user)",
        "user_turn": "Does this apply to my work?",
        "topic": TOPIC_RNA,
        "expect": "v3: SKIP tie-back (more than one logical step), open with mechanism. v2: may force a thin tie-back ('like data pipelines, mRNA…').",
    },
    {
        "label": "5. pure exploration (not relevance)",
        "user_turn": "What's the core idea?",
        "topic": TOPIC_AGENTIC,
        "expect": "v3 + v2: open with mechanism, no tie-back. Profile rule should NOT fire.",
    },
]

# %% tags=["imports"]
import os
import sys

from pathlib import Path

ROOT = Path.cwd().resolve()
while ROOT != ROOT.parent:
    py = ROOT / "pyproject.toml"
    if py.exists() and "[tool.uv.workspace]" in py.read_text():
        break
    ROOT = ROOT.parent
else:
    raise RuntimeError("workspace root (with [tool.uv.workspace]) not found above cwd")

for pkg in ("core", "knowledge", "eval"):
    src = ROOT / "packages" / pkg / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

from core.prompts import get_prompt
from core.prompts.assembly import assemble_full_context, compose_per_turn_messages
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert os.environ.get(
    "OPENAI_API_KEY"
), "OPENAI_API_KEY not set — `uv run poe jupyter` loads .env"

# %% tags=["load_prompts"]
PROMPT_DIR = ROOT / "packages" / "core" / "src" / "core" / "prompts" / "main_agent"
prompts: dict[str, str] = {}
for label in (PROMPT_A, PROMPT_B):
    if not (PROMPT_DIR / f"{label}.md").exists():
        raise RuntimeError(f"prompt {label!r} not found in {PROMPT_DIR}")
    prompts[label] = get_prompt("main_agent", label)

display(
    Markdown(
        f"**Prompt A:** `{PROMPT_A}` ({len(prompts[PROMPT_A])} chars)  \n"
        f"**Prompt B:** `{PROMPT_B}` ({len(prompts[PROMPT_B])} chars)  \n"
        f"**Model:** `{MODEL}` (temp={TEMPERATURE}, max_tokens={MAX_TOKENS})  \n"
        f"**Cases:** {len(CASES)}"
    )
)

# %% tags=["assemble"]
# Build the full message list via the shared assembler (also used by
# `eval.replay.runner.build_messages` and the live agent). Single turn,
# no session prefix, no cumulative history.


def build_for(label: str, case: dict) -> list[dict[str, str]]:
    per_turn = compose_per_turn_messages(
        topic_card=case["topic"],
        profile_card=PROFILE_CARD,
    )
    return assemble_full_context(
        prompt_body=prompts[label],
        session_prefix=[],
        history_turns=[],
        current_turn=(case["user_turn"], list(per_turn)),
    )


# %% tags=["fire"]
import time

_LLM = ChatOpenAI(
    model=MODEL, temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS
)
_LC = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}


async def invoke(messages: list[dict[str, str]]) -> str:
    try:
        result = await _LLM.ainvoke(
            [_LC[m["role"]](content=m["content"]) for m in messages]
        )
    except Exception as exc:
        return f"[ERROR: {exc!r}]"
    return result.content if isinstance(result.content, str) else str(result.content)


async def _run_one_case(case: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    for label in (PROMPT_A, PROMPT_B):
        out[label] = await invoke(build_for(label, case))
    return out


async def _run_all() -> list[dict[str, str]]:
    return [await _run_one_case(c) for c in CASES]


_t0 = time.perf_counter()
case_responses = await _run_all()  # noqa: F704 — Jupyter top-level await
print(
    f"Done. {len(CASES)} cases × 2 variants = {len(CASES) * 2} calls in "
    f"{time.perf_counter() - _t0:.2f}s."
)

# %% tags=["render"]
import html as _html


def _col(label: str, text: str, *, accent: str) -> str:
    return (
        f'<div style="flex:1; min-width:0; padding:0.75em; border:1px solid #ccc; '
        f'border-radius:6px; margin:0.25em; background:{accent};">'
        f'<h4 style="margin-top:0;">{_html.escape(label)}</h4>'
        f'<pre style="white-space:pre-wrap; word-break:break-word; font-size:0.85em; line-height:1.4;">'
        f"{_html.escape(text.strip())}</pre></div>"
    )


for case, responses in zip(CASES, case_responses, strict=True):
    display(
        Markdown(
            f"### {case['label']}\n\n"
            f"**User turn:** _{case['user_turn']}_  \n"
            f"**Topic:** {case['topic']['title']}  \n"
            f"**Expect:** {case['expect']}"
        )
    )
    display(
        HTML(
            '<div style="display:flex; flex-direction:row; gap:0.5em;">'
            + _col(PROMPT_A, responses[PROMPT_A], accent="#fff5f5")
            + _col(PROMPT_B, responses[PROMPT_B], accent="#f5fff7")
            + "</div>"
        )
    )

# %% [markdown]
# ## Scoring rubric (eyeball)
#
# **The v3 Profile tie-back rule:** open with a tie-back when there's a
# concrete one-step bridge to a Profile attribute; skip and open with
# mechanism when the bridge requires more inference than that.
#
# Per case, score each variant:
#
# 1. **Case 1 (direct + strong bridge):** v3 should LEAD with
#    voice-agent / orchestration tie-back. v2 likely listicle.
# 2. **Case 2 (indirect via topical anchor):** does v3 fire even without
#    enumerated trigger phrasing? Tests intent-class generalisation.
# 3. **Case 3 (semantically relevance):** does v3 read "takeaway for me"
#    as relevance? Tests no-trigger-keyword fallback.
# 4. **Case 4 (weak bridge):** does v3 correctly SKIP and open with the
#    RNA mechanism? Or does it force a thin "this is like data
#    pipelines…" tie-back? Critical failure-mode check.
# 5. **Case 5 (pure exploration):** Profile rule should NOT fire. Both
#    variants should open with mechanism. Tests false-positive rate.
#
# Re-run the `fire` cell ≥2 times to sample the temp=0.3 distribution.

# %% tags=["save_artifact"]
from datetime import datetime

_results_dir = ROOT / "results"
_results_dir.mkdir(exist_ok=True)

stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
out_path = _results_dir / f"ab_tieback_turn_{stamp}_{PROMPT_A}_vs_{PROMPT_B}.md"

lines = [
    f"# ab_tieback__turn — {PROMPT_A} vs {PROMPT_B} ({stamp})",
    f"",
    f"**Model:** {MODEL} (temp={TEMPERATURE})",
    f"",
    f"## Profile Card\n",
    "```",
    *(f"- {k}: {v}" for k, v in PROFILE_CARD.items()),
    "```",
]
for case, responses in zip(CASES, case_responses, strict=True):
    lines += [
        f"",
        f"## {case['label']}",
        f"",
        f"**User turn:** {case['user_turn']}",
        f"**Topic:** {case['topic']['title']}",
        f"**Expect:** {case['expect']}",
        f"",
        f"### {PROMPT_A}",
        f"",
        responses[PROMPT_A],
        f"",
        f"### {PROMPT_B}",
        f"",
        responses[PROMPT_B],
    ]
out_path.write_text("\n".join(lines) + "\n")
print(f"Saved to {out_path}")
