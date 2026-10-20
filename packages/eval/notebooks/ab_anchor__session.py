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
# # `anchor_mechanism` measurement — does anchor injection earn its keep?
#
# Sibling of `ab_policy__session.ipynb`. Same substrate (`eval.session_replays`),
# different question: instead of testing intent-classifier / anchor-rotation
# *overrides* (which manipulate `ReplayTurn.policy` values that the production
# composer now suppresses), this notebook **swaps `compose_policy_message`
# itself per leg** to directly test whether anchor injection adds value.
#
# **Why a different notebook is needed.** The 2026-05-29 hotfix at
# `packages/core/src/core/prompts/composers.py:168` hardcoded suppression of
# the `Anchor on: <hook_anchor>` line. Today's `rotate_anchor` /
# `reclassify_intent` overrides mutate values that never reach the LLM. To
# test the *injection itself*, the composer has to vary.
#
# **Three legs:**
#
# 1. `leg1_current` — composer un-patched (anchor suppressed; matches prod today).
# 2. `leg2_anchor_on` — composer re-emits `Anchor on: <hook_anchor>` (pre-hotfix shape).
# 3. `leg3_no_policy` — composer returns `""`. Approximates 'delete the policy block
#     entirely' (the 'Notion idea' variant). Caveat: an empty system message still
#     appears in the message list — OpenAI handles it gracefully, but the production
#     realisation of this leg would skip the call entirely.
#
# **Scoring:** ad-hoc 3-dimension LLM judge per turn (specificity / focus / fit).
# Single-rubric, single-judge — directional evidence, not statistical significance.
# Phase B of the substrate plan would harden this; for a one-time measurement
# this is enough.
#
# Pick `SESSION_ID` from sessions with visible lock-in (≥4 consecutive same-anchor
# turns). Query at the top of the next cell shows how to find them.
#

# %%
# Configuration — point at a session with visible lock-in.
#
# Pick a session with high consecutive-anchor repeats. Query:
#   sqlite3 data/sessions.db "
#     WITH gaps AS (SELECT session_id, turn_index, hook_anchor,
#       turn_index - ROW_NUMBER() OVER (PARTITION BY session_id, hook_anchor ORDER BY turn_index) AS grp
#       FROM policy_log WHERE hook_anchor != ''),
#     runs AS (SELECT session_id, hook_anchor, COUNT(*) AS run_len FROM gaps GROUP BY 1,2,grp)
#     SELECT session_id, MAX(run_len) FROM runs GROUP BY 1 HAVING MAX(run_len) >= 4 ORDER BY 2 DESC"
import re

# post-PR #311 (v2 label, faithful prompt body); 6 max consecutive same-anchor turns;
# ran 2026-05-27 BEFORE the 2026-05-29 anchor-suppression hotfix so live agent injected
# the anchor — comparison vs recorded validates leg2_anchor_on
SESSION_ID: str = "newsletter-94b0b07bf9ec"
PROMPT_LABEL: str = "v2"
MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 1024
TURN_LIMIT: int = 21

JUDGE_MODEL: str = "gpt-4.1-mini"
JUDGE_TEMPERATURE: float = 0.1

# Lock-rate probe — leave as None to auto-derive from the session's top anchor,
# or set explicitly (e.g. re.compile(r"\b(gce|monte carlo)\b", re.I)) to match a
# specific concept. Inspect: SELECT hook_anchor, COUNT(*) FROM policy_log
# WHERE session_id=? GROUP BY 1 ORDER BY 2 DESC.
LOCK_TERMS: re.Pattern | None = None

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
CORPUS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/corpus.db"


# %%
# Imports + workspace path setup.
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
import json

from collections import Counter

from core.prompts import composers, get_prompt
from core.prompts.composers import ResponsePolicy
from eval.session_replays import SessionReplay, run_ab
from IPython.display import HTML, Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found: {SESSIONS_DB}"
assert Path(CORPUS_DB).exists(), f"corpus.db not found: {CORPUS_DB}"
assert os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY not set"


# %%
# Load session + lock-in diagnostic.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    corpus_db_path=Path(CORPUS_DB),
)
meta = replay.metadata()
prompt_body = get_prompt("main_agent", PROMPT_LABEL)
loaded_turns = replay.turns(limit=TURN_LIMIT)

anchors = [t.policy.hook_anchor for t in loaded_turns]
top_anchor, top_n = Counter(a for a in anchors if a).most_common(1)[0]
distinct = len({a for a in anchors if a})

if LOCK_TERMS is None:
    # Auto-derive — pick the 4 longest distinctive words (>=4 chars, not stop words).
    _stop = {
        "with",
        "that",
        "this",
        "from",
        "into",
        "upon",
        "over",
        "under",
        "during",
        "each",
        "both",
        "more",
        "most",
        "some",
        "such",
        "and",
        "the",
        "for",
        "are",
        "but",
        "not",
        "can",
        "will",
        "have",
        "has",
    }
    _words = sorted(
        {
            w
            for w in re.findall(r"[a-zA-Z]{4,}", top_anchor or "")
            if w.lower() not in _stop
        },
        key=len,
        reverse=True,
    )[:4]
    LOCK_TERMS = re.compile(
        r"\b(" + "|".join(re.escape(w) for w in _words) + r")\b", re.I
    )

display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at[:19]}`)  \n"
        f"**Loaded turns:** {len(loaded_turns)}  \n"
        f"**Distinct anchors selected:** {distinct}  \n"
        f"**Top anchor:** {top_n}/{len(anchors)} ({top_n/len(anchors):.0%}) — "
        f"`{(top_anchor or '')[:80]}…`  \n"
        f"**Lock-rate probe:** `{LOCK_TERMS.pattern}`"
    )
)


# %%
# LLM adapter shared across legs.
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
# Define three composer variants — the load-bearing per-leg knob.
#
# leg1: production composer (anchor suppressed by hotfix).
# leg2: anchor RE-EMITTED — what we'd ship if rotation were added back.
# leg3: NO policy injection at all — the Notion-idea variant.

PROD_COMPOSE = composers.compose_policy_message  # snapshot for leg1 + restore


def _compose_with_anchor(policy: ResponsePolicy) -> str:
    """Pre-hotfix shape — re-emits the Anchor on line when non-empty."""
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
    """Suppress the policy injection entirely (Notion idea)."""
    return ""


# Each leg now carries (composer_fn, prompt_label). The composer toggles
# whether/how the policy block is emitted; the prompt_label selects which
# main_agent prompt body to run against. leg4_notion is the faithful
# Notion-idea simulation — no policy machinery AND a prompt body that
# absorbs the shape-of-response guidance (v4-no-policy).
LEGS: dict[str, tuple[callable, str]] = {
    "leg1_current": (PROD_COMPOSE, PROMPT_LABEL),
    "leg2_anchor_on": (_compose_with_anchor, PROMPT_LABEL),
    "leg3_no_policy": (_compose_empty, PROMPT_LABEL),
    "leg4_notion": (_compose_empty, "v4-no-policy"),
}


@contextmanager
def _patched_composer(fn):
    """Swap `composers.compose_policy_message` for the duration of the block.

    Post-import-seam-refactor (anchor decision path §2.2), assembly.py calls
    composers.X via module-attribute lookup at runtime, so a single patch on
    composers propagates into assembly without needing a dual patch.
    """
    orig = composers.compose_policy_message
    composers.compose_policy_message = fn
    try:
        yield
    finally:
        composers.compose_policy_message = orig


# Sanity: confirm the legs actually produce distinct outputs on a sample policy.
sample_policy = loaded_turns[0].policy
for label, (fn, plabel) in LEGS.items():
    sample = fn(sample_policy)
    print(f"  {label:>16} ({plabel}): {sample!r}")


# %% [markdown]
# ## Run all three legs
#
# Each leg reuses the SAME prompt body. Sequential runs (not parallel) because
# each leg swaps the global `composers.compose_policy_message`. `run_ab`'s own
# per-variant fan-out is unused — each leg is a single-variant pass.
#
# `TURN_LIMIT` × 3 legs ≈ 60-ish calls. ~2-3 min wall time.
#

# %%
# Cache prompt bodies per label so we don't re-load on every iteration.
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
# ## Lock-rate metric
#
# Same diagnostic as `ab_policy__session.ipynb`: % of leg responses that
# mention the dominant anchor concept (`LOCK_TERMS`). Production recorded
# responses also scored so you have a real-world reference.
#


# %%
def lock_rate(strings):
    return sum(1 for s in strings if LOCK_TERMS.search(s or "")) / max(1, len(strings))


recorded = [t.recorded_response for t in results["leg1_current"].turns]
rec_rate = lock_rate(recorded)
print(f"{'leg':>18}  {'lock_rate':>10}  {'Δ vs recorded':>16}")
print(f"{'recorded (live)':>18}  {rec_rate:>10.0%}  {'-':>16}")
for label, res in results.items():
    plabel = LEGS[label][1]
    responses = [t.responses[plabel] for t in res.turns]
    rate = lock_rate(responses)
    print(f"{label:>18}  {rate:>10.0%}  {(rate - rec_rate):>+16.0%}")


# %% [markdown]
# ## Ad-hoc richness judge (3-dimension, structured output)
#
# Phase B of the substrate plan would harden this with a long rubric +
# inter-rater self-eval. For a one-shot anchor measurement, a tight 3-
# dimension judge is enough to get directional signal. Pinned via
# pydantic `RichnessScore`.
#

# %%
from pydantic import BaseModel, Field


class RichnessScore(BaseModel):
    specificity: int = Field(
        ge=1, le=5, description="Cites named entities / numbers / examples vs. abstract"
    )
    focus: int = Field(
        ge=1, le=5, description="Orients around one concept (high) vs. sprawls (low)"
    )
    fit: int = Field(ge=1, le=5, description="Answers what the user actually asked")
    why: str = Field(max_length=300)


_JUDGE = ChatOpenAI(
    model=JUDGE_MODEL, temperature=JUDGE_TEMPERATURE
).with_structured_output(RichnessScore, include_raw=False)

_JUDGE_PROMPT = (
    "You score a voice-agent response on three dimensions, 1-5 each.\n\n"
    "Dimensions:\n"
    "- specificity: does the response cite named entities, numbers, or concrete "
    "examples\n"
    "  drawn from the Topic Card / user context? (5 = many specifics, 1 = abstract)\n"
    "- focus: does the response orient around ONE concept tightly, or sprawl\n"
    "  across many unrelated points? (5 = tight focus, 1 = sprawl)\n"
    "- fit: does the response answer what the user actually asked, or pivot to\n"
    "  what the agent wanted to say? (5 = direct fit, 1 = topic drift)\n\n"
    "Return a structured score with a short 'why' (≤ 300 chars) citing specifics."
)


async def judge_turn(
    *, user_turn: str, response: str, topic_card: dict
) -> RichnessScore:
    messages = [
        SystemMessage(content=_JUDGE_PROMPT),
        HumanMessage(
            content=json.dumps(
                {
                    "user_turn": user_turn,
                    "topic_card": topic_card,
                    "response": response,
                },
                indent=2,
            )
        ),
    ]
    return await _JUDGE.ainvoke(messages)


# %%
# Score every (leg, turn) pair. 3 legs × TURN_LIMIT turns ≈ 60 judge calls.
from dataclasses import dataclass


@dataclass(frozen=True)
class Judgement:
    leg: str
    ordinal: int
    user_turn: str
    response: str
    score: RichnessScore


judgements: list[Judgement] = []

for label, res in results.items():
    plabel = LEGS[label][1]
    print(f"judging {label}...")
    coros = []
    for t, replay_turn in zip(res.turns, loaded_turns):
        coros.append(
            judge_turn(
                user_turn=t.user_text,
                response=t.responses[plabel],
                topic_card=replay_turn.topic_card,
            )
        )
    scores = await asyncio.gather(*coros, return_exceptions=True)
    for t, score in zip(res.turns, scores):
        if isinstance(score, Exception):
            print(f"    turn {t.ordinal}: judge failed — {score!r}")
            continue
        judgements.append(
            Judgement(
                leg=label,
                ordinal=t.ordinal,
                user_turn=t.user_text,
                response=t.responses[plabel],
                score=score,
            )
        )
print(f"done. {len(judgements)} judgements.")


# %% [markdown]
# ## Aggregate verdict
#
# Per-leg mean scores plus dimension breakdown. Look for:
# - which leg wins on `focus` (rotation/deletion should beat suppressed-but-locked if
#   anchor matters)
# - which leg wins on `specificity` (anchor injection should help if it's load-bearing)
# - whether `leg3_no_policy` is comparable to `leg1` / `leg2` — that's the Notion-idea
#   call
#

# %%
from statistics import mean

by_leg: dict[str, list[Judgement]] = {label: [] for label in LEGS}
for j in judgements:
    by_leg[j.leg].append(j)

print(
    f"{'leg':>18}  {'n':>3}  {'specificity':>11}  {'focus':>6}  {'fit':>5}  "
    f"{'total':>5}"
)
for label, js in by_leg.items():
    if not js:
        continue
    sp = mean(j.score.specificity for j in js)
    fo = mean(j.score.focus for j in js)
    fi = mean(j.score.fit for j in js)
    print(
        f"{label:>18}  {len(js):>3}  {sp:>11.2f}  {fo:>6.2f}  {fi:>5.2f}  "
        f"{(sp+fo+fi):>5.2f}"
    )


# %% [markdown]
# ## Side-by-side per-turn render — eyeball pass
#
# For each turn, show user text + the three leg responses + their judge
# scores. Scroll through and confirm the numeric verdict matches the
# qualitative read. If the numbers say leg3 wins but every leg3 response
# feels worse, the rubric is wrong, not the data.
#


# %%
def html_for_judgement(j):
    s = j.score
    color = (
        "#1b7d2e"
        if (s.specificity + s.focus + s.fit) / 3 >= 4
        else ("#cc8800" if (s.specificity + s.focus + s.fit) / 3 >= 3 else "#a72929")
    )
    return (
        f"<div style='border-left:3px solid {color};padding:0.5em;margin:0.3em 0;"
        "font-size:0.9em'>"
        f"<b>{j.leg}</b> · spec={s.specificity} foc={s.focus} fit={s.fit} "
        f"<span style='color:#888'>· {s.why}</span><br>"
        "<pre style='white-space:pre-wrap;background:#f8f8f8;padding:0.5em;"
        f"margin:0.3em 0;font-size:0.85em'>{j.response[:1200]}</pre>"
        f"</div>"
    )


by_ord: dict[int, dict[str, Judgement]] = {}
for j in judgements:
    by_ord.setdefault(j.ordinal, {})[j.leg] = j

for ord_idx in sorted(by_ord):
    pack = by_ord[ord_idx]
    if not pack:
        continue
    sample = next(iter(pack.values()))
    html_blocks = "".join(
        html_for_judgement(pack[label]) for label in LEGS if label in pack
    )
    display(
        HTML(
            "<div style='border:1px solid #ccc;border-radius:6px;padding:0.6em;"
            "margin:0.5em 0'>"
            f"<b>Turn {ord_idx}</b> · {sample.user_turn[:200]}"
            f"{html_blocks}</div>"
        )
    )


# %% [markdown]
# ## Decision rule
#
# From the aggregate table above:
#
# - **If `leg3_no_policy` ≥ `leg2_anchor_on` ≥ `leg1_current` on total score** → the
#   Notion idea ('delete intent_classifier + policy router; reshape policy_log as
#   descriptive observability') is directionally validated. Next session deletes the
#   policy machinery. Close tasks #1, #3, #10, #12.
# - **If `leg2_anchor_on` ≥ `leg3_no_policy` AND `leg2_anchor_on` > `leg1_current`** →
#   anchor injection earns its keep IF rotation is added. Task #1 (rotation) + task #3
#   (shorter values) become worth shipping.
# - **If `leg1_current` is competitive with both alternatives** → the hotfix-suppressed
#   state is fine. Close #1 + #3 as not worth doing. The substrate paid off by saying
#   'stop, don't patch'.
#
# Caveats:
# - N = 1 session × 1 judge × 1 sample per turn. Directional, not significant.
# - Re-run on 2-3 more lock-in sessions before locking in the decision (loop the
#   SESSION_ID config).
# - The judge isn't self-eval'd; if its scores feel surprising vs the eyeball render,
#   suspect the rubric first.
#
