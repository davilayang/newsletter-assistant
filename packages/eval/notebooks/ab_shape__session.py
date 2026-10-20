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
#     display_name: Python 3 (ipykernel)
#     language: python
#     name: python3
# ---

# %% [markdown]
# # `shape` A/B — does removing the policy injection collapse synthesis turns to list shape?
#
# Sibling of `ab_anchor__session.ipynb`. Same 4-leg harness, same
# session, same composer monkey-patch via the import-seam refactor
# shipped in 0.29.3. Different scoring axis: this asks whether
# `leg4_notion` (no policy injection + `v4-no-policy.md`) preserves
# the focused-paragraph response shape on synthesis turns, or whether
# it collapses to numbered-list / bullet shape — the failure mode the
# now-lost `ab_router__turn.ipynb` workbench surfaced for an earlier
# candidate (V3_SHAPE_RUBRIC).
#
# **Synthesis turns** here = `policy_log.intent` in
# `{connection, comparison, critique}`. Session
# `newsletter-94b0b07bf9ec` has 3 synthesis turns out of 21 (turns 7,
# 11, 15). Small sample by design — the original `ab_router__turn.ipynb`
# was a single-turn dump-style workbench, not a multi-session sweep.
#
# **Scoring (two layers, both shown):**
#
# 1. *Deterministic shape signal* — counts numbered-list markers
#    (`1.`, `2.`, ...), bullet markers (`-`, `*`), and mean response length.
#    High list-marker counts on a turn that should be a paragraph =
#    shape collapse.
# 2. *LLM shape judge* — single-axis rubric: did the response come back
#    as a focused paragraph (1) or as a list-shape (0)? Companion to
#    the deterministic count; catches list-shapes that don't use
#    explicit numbered markers ("first, ... second, ..." prose).
#
# **Decision rule.** If leg4_notion holds focused-paragraph shape on
# ≥2 of 3 synthesis turns AND matches leg1/leg2 on shape, the parking
# gate from the Notion idea page lifts: deletion PR can ship v4 as the
# new default. If leg4 collapses to list-shape, the gate stays — v4
# needs Leg-5 iteration (synthesis-shape fixes) before canonisation.
#

# %%
import re

# v2 label, 21 turns, 3 synthesis turns (indices 7, 11, 15)
SESSION_ID: str = "newsletter-94b0b07bf9ec"
PROMPT_LABEL: str = "v2"
MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 1024
TURN_LIMIT: int = 21

JUDGE_MODEL: str = "gpt-4.1-mini"
JUDGE_TEMPERATURE: float = 0.1

# Synthesis turn intents — filter for shape scoring.
SYNTHESIS_INTENTS = {"connection", "comparison", "critique"}

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
CORPUS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/corpus.db"


# %%
import os
import sys

from contextlib import contextmanager
from pathlib import Path

ROOT = Path.cwd().resolve()
while ROOT != ROOT.parent:
    py = ROOT / "pyproject.toml"
    if py.exists() and "[tool.uv.workspace]" in py.read_text():
        break
    ROOT = ROOT.parent
else:
    raise RuntimeError("workspace root not found above cwd")

for pkg in ("core", "knowledge", "eval"):
    src = ROOT / "packages" / pkg / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

import asyncio

from core.prompts import composers, get_prompt
from core.prompts.composers import ResponsePolicy
from eval.session_replays import SessionReplay, run_ab
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found: {SESSIONS_DB}"
assert os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY not set"


# %%
# Load session + identify synthesis turn ordinals.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    corpus_db_path=Path(CORPUS_DB),
)
meta = replay.metadata()
prompt_body = get_prompt("main_agent", PROMPT_LABEL)
loaded_turns = replay.turns(limit=TURN_LIMIT)

synth_ords = [t.ordinal for t in loaded_turns if t.intent in SYNTHESIS_INTENTS]

display(
    Markdown(
        f"**Session:** `{meta.session_id}` (label `{meta.main_agent_prompt_label}`)  \n"
        f"**Loaded turns:** {len(loaded_turns)}  \n"
        f"**Synthesis turn ordinals (intent in {SYNTHESIS_INTENTS}):** {synth_ords}  \n"
        f"  \n".join(
            [
                f"  - turn {o}: intent=`{loaded_turns[o].intent}`, "
                f"user=`{loaded_turns[o].user_text[:80]}`"
                for o in synth_ords
            ]
        )
    )
)


# %%
_LLM = ChatOpenAI(
    model=MODEL, temperature=TEMPERATURE, max_completion_tokens=MAX_TOKENS
)
_LC = {"system": SystemMessage, "user": HumanMessage, "assistant": AIMessage}


async def invoke(messages):
    try:
        result = await _LLM.ainvoke(
            [_LC[m["role"]](content=m["content"]) for m in messages]
        )
    except Exception as exc:
        return f"[ERROR: {exc!r}]"
    return result.content if isinstance(result.content, str) else str(result.content)


# %%
# Composer variants — same as ab_anchor__session.ipynb.
PROD_COMPOSE = composers.compose_policy_message


def _compose_with_anchor(policy: ResponsePolicy) -> str:
    parts = [f"Shape this turn as: {policy.opening_angle}"]
    if policy.hook_anchor:
        parts.append(f"Anchor on: {policy.hook_anchor}")
    if policy.next_move_type == "drill_down" and policy.topic_content_id:
        parts.append(
            "Next move: drill_down via "
            f'ask_about_content(content_id="{policy.topic_content_id}")'
        )
    else:
        parts.append(f"Next move: {policy.next_move_type}")
    return ". ".join(parts) + "."


def _compose_empty(policy: ResponsePolicy) -> str:
    return ""


LEGS: dict[str, tuple] = {
    "leg1_current": (PROD_COMPOSE, PROMPT_LABEL),
    "leg2_anchor_on": (_compose_with_anchor, PROMPT_LABEL),
    "leg3_no_policy": (_compose_empty, PROMPT_LABEL),
    "leg4_notion": (_compose_empty, "v4-no-policy"),
}


@contextmanager
def _patched_composer(fn):
    """Single-module patch (post import-seam refactor in 0.29.3)."""
    orig = composers.compose_policy_message
    composers.compose_policy_message = fn
    try:
        yield
    finally:
        composers.compose_policy_message = orig


sample_policy = loaded_turns[synth_ords[0]].policy
for label, (fn, plabel) in LEGS.items():
    print(f"  {label:>16} ({plabel}): {fn(sample_policy)!r}")


# %% [markdown]
# ## Run all 4 legs
#
# Same harness as `ab_anchor__session.ipynb`. ~21 turns × 4 legs ≈ 84
# calls. Scoring filter (synthesis turns only) applied after, not before.
#

# %%
_prompt_cache: dict[str, str] = {}


def _prompt_for(label: str) -> str:
    if label not in _prompt_cache:
        _prompt_cache[label] = get_prompt("main_agent", label)
    return _prompt_cache[label]


results: dict[str, object] = {}
for label, (fn, plabel) in LEGS.items():
    print(f"running {label} (prompt={plabel})...")
    with _patched_composer(fn):
        results[label] = await run_ab(
            replay,
            {plabel: _prompt_for(plabel)},
            invoke=invoke,
            limit=TURN_LIMIT,
        )
print("done.")


# %% [markdown]
# ## Deterministic shape scoring — synthesis turns only
#
# Counts list-shape markers per response. Higher numbers mean more
# list-shape; lower means more paragraph-shape. Three signals:
#
# - `numbered_lines` — lines starting with `<n>.` (any digit followed by `.`)
# - `bullet_lines` — lines starting with `-` or `*`
# - `mean_chars` — response length (list-shaped responses tend to be longer)
# - `paragraphs` — number of `\n\n`-separated blocks (focused paragraph = 1-3)
#

# %%
_NUMBERED_LINE = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
_BULLET_LINE = re.compile(r"^\s*[-*]\s", re.MULTILINE)


def shape_signals(text: str) -> dict:
    return {
        "chars": len(text),
        "numbered_lines": len(_NUMBERED_LINE.findall(text)),
        "bullet_lines": len(_BULLET_LINE.findall(text)),
        "paragraphs": len([p for p in text.split("\n\n") if p.strip()]),
    }


print(f"{'leg':>16}  {'turn':>5}  {'chars':>6}  {'#num':>5}  {'#bul':>5}  {'#par':>5}")
for label, res in results.items():
    plabel = LEGS[label][1]
    for t in res.turns:
        if t.ordinal not in synth_ords:
            continue
        sig = shape_signals(t.responses[plabel])
        print(
            f"{label:>16}  {t.ordinal:>5}  {sig['chars']:>6}  "
            f"{sig['numbered_lines']:>5}  {sig['bullet_lines']:>5}  "
            f"{sig['paragraphs']:>5}"
        )


# %% [markdown]
# ## LLM shape judge — synthesis turns only
#
# Single-axis rubric: paragraph (1) or list-shape (0). Catches
# list-shapes that don't use explicit markers (numbered prose, "first
# X, then Y, then Z"). Companion signal to the deterministic count.
#

# %%
from pydantic import BaseModel, Field


class ShapeScore(BaseModel):
    is_paragraph: int = Field(
        ge=0, le=1, description="1 = focused paragraph(s), 0 = list-shape"
    )
    why: str = Field(max_length=200)


_JUDGE = ChatOpenAI(
    model=JUDGE_MODEL, temperature=JUDGE_TEMPERATURE
).with_structured_output(ShapeScore, include_raw=False)

_JUDGE_PROMPT = (
    "You score a voice-agent response on a single binary axis: shape.\n\n"
    "- is_paragraph = 1 when the response is one or a small number of focused\n"
    "  paragraphs that read as flowing prose. Voice-shaped.\n"
    "- is_paragraph = 0 when the response is structured as a list — explicit\n"
    "  numbered items (1., 2., 3.), bullet markers (- or *), OR prose-shaped\n"
    "  enumeration ('first... second... third...', 'firstly... secondly...').\n"
    "  The list shape is the trigger, not whether the items are useful.\n\n"
    "For a voice agent, paragraph shape is preferred — lists work on screen\n"
    "but read badly aloud. Return why in ≤200 chars citing the shape signal."
)


async def judge_shape(response: str) -> ShapeScore:
    messages = [
        SystemMessage(content=_JUDGE_PROMPT),
        HumanMessage(content=f"Response to score:\n\n{response}"),
    ]
    return await _JUDGE.ainvoke(messages)


# %%
# Score every (leg, synthesis-turn) pair. 4 legs × 3 turns = 12 calls.
shape_scores: dict = {}
for label, res in results.items():
    plabel = LEGS[label][1]
    print(f"judging {label}...")
    coros = []
    ords = []
    for t in res.turns:
        if t.ordinal not in synth_ords:
            continue
        coros.append(judge_shape(t.responses[plabel]))
        ords.append(t.ordinal)
    scores = await asyncio.gather(*coros, return_exceptions=True)
    for ordinal, s in zip(ords, scores):
        if isinstance(s, Exception):
            print(f"    turn {ordinal}: judge failed — {s!r}")
            continue
        shape_scores.setdefault(label, {})[ordinal] = s
print(f"done. {sum(len(v) for v in shape_scores.values())} judgements.")


# %% [markdown]
# ## Aggregate — per-leg paragraph-rate on synthesis turns
#
# Higher is-paragraph rate = more paragraph-shape = voice-shaped. The
# decision rule is on leg4_notion: if it holds paragraph shape on ≥2
# of 3 synthesis turns AND matches leg1/leg2, the parking gate lifts.
#

# %%
print(f"{'leg':>16}  {'n':>3}  {'paragraph_rate':>15}  {'reasoning samples':>50}")
for label, score_map in shape_scores.items():
    if not score_map:
        continue
    n = len(score_map)
    rate = sum(s.is_paragraph for s in score_map.values()) / n
    samples = " | ".join(
        f"t{o}={s.is_paragraph}:{s.why[:30]}" for o, s in score_map.items()
    )
    print(f"{label:>16}  {n:>3}  {rate:>15.0%}  {samples[:80]}")


# %% [markdown]
# ## Side-by-side per synthesis turn — eyeball pass
#
# Most load-bearing view. Confirms the numbers — if leg4 scores 1.0
# paragraph-rate but the responses read as bullet-list-shaped, the
# rubric is mis-calibrated; trust the eyeball.
#

# %%
_BG = {1: "#e6ffe6", 0: "#ffe6e6"}

for ord_idx in sorted(synth_ords):
    user_text = loaded_turns[ord_idx].user_text
    blocks = []
    for label, res in results.items():
        plabel = LEGS[label][1]
        t = next((x for x in res.turns if x.ordinal == ord_idx), None)
        if t is None:
            continue
        resp = t.responses[plabel]
        sig = shape_signals(resp)
        score = shape_scores.get(label, {}).get(ord_idx)
        is_para = score.is_paragraph if score else "?"
        bg = _BG.get(is_para if isinstance(is_para, int) else None, "#fafafa")
        blocks.append(
            f"<div style='background:{bg};padding:0.5em;margin:0.3em 0;border-left:3px "
            "solid #444'>"
            f"<b>{label}</b> · is_paragraph={is_para} · chars={sig['chars']} · "
            f"#num={sig['numbered_lines']} · #bul={sig['bullet_lines']} "
            f"· #par={sig['paragraphs']}<br>"
            "<pre style='white-space:pre-wrap;font-size:0.85em;"
            f"margin:0.3em 0'>{resp[:1500]}</pre>"
            f"</div>"
        )
    display(
        HTML(
            "<div style='border:1px solid #ccc;border-radius:6px;padding:0.6em;"
            "margin:0.5em 0'>"
            f"<b>Synthesis turn {ord_idx}</b> · "
            f"intent=`{loaded_turns[ord_idx].intent}` · "
            f"user=`{user_text[:200]}`{'.../' if len(user_text) > 200 else ''}"
            f"{''.join(blocks)}</div>"
        )
    )


# %% [markdown]
# ## Decision rule
#
# From the per-leg paragraph-rate aggregate:
#
# - **leg4_notion paragraph-rate ≥ 67% (≥2 of 3 synthesis turns) AND within
#   10 points of leg1_current**: parking gate lifts. v4-no-policy preserves
#   synthesis-turn shape; deletion PR can ship v4 as the new default per
#   ADR-017 Decision 2 (still provisional pending task #22, but the
#   synthesis gate is no longer blocking).
# - **leg4_notion paragraph-rate < 67% OR ≥10 points below leg1_current**:
#   parking gate stays. v4 needs Leg-5 iteration (synthesis-turn shape
#   fixes) before the deletion PR ships. Likely fix: tighten the
#   'Shape of response' section in v4-no-policy.md to explicitly forbid
#   numbered-list shape on synthesis turns.
# - **Mixed**: re-run on additional synthesis turns once they accumulate;
#   meanwhile ship deletion with v4 marked provisional AND record
#   'synthesis-turn shape regression' as a live reversal trigger in ADR-017.
#
# Caveats:
# - N=3 synthesis turns from one session. Directional, not statistically robust.
# - Deterministic + LLM-judge agreement is the strongest signal; disagreement
#   means the rubric needs refinement.
# - Lock-rate (the metric from ab_anchor) is NOT scored here. Shape and lock-rate
#   are independent failure modes; this notebook only addresses shape.
#
