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

# %% [markdown] tags=["header"]
# # `response_policy` A/B — diagnose & fix anchor-lock symptoms
#
# Sibling of `ab_prompt__session.ipynb`. Same substrate (`eval.session_replays`),
# different knob: instead of swapping the **prompt body**, swap the
# **policy / intent classification** layer via `eval.session_replays.overrides`.
#
# Designed for the lock-in bug class: production `policy_log` keeps
# picking the same `hook_anchor` turn after turn → the LLM faithfully
# executes the directive and stays glued to one concept. Prompt-level
# fixes don't help (verified — see PR #320 discussion). The fix has to
# live upstream, in the intent classifier or policy rule.
#
# **Three branches per turn:**
#
# 1. `baseline` — same prompt, no override (reproduces production)
# 2. `explore_intent` — `reclassify_intent` predicate fires `explore`-like
#    intent on "tell me something else" / "what else" turns
# 3. `anchor_rotation` — `rotate_anchor` forces a different Topic Card
#    attribute when the same anchor has been used >`MAX_CONSECUTIVE` turns
#
# Diagnostic metric: **lock-rate** — % of replay responses containing the
# dominant Topic Card concept (case-insensitive substring of an anchor
# term you set in `LOCK_TERMS`).

# %% tags=["config", "parameters"]
# Configuration — point at the buggy session, name the lock concept.
import re

SESSION_ID: str = "newsletter-94b0b07bf9ec"
PROMPT_LABEL: str = "v2"  # the recorded prompt (held fixed across branches)

MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.3
MAX_TOKENS: int = 1024
TURN_LIMIT: int = 21

# Lock-rate probe — set these to the concept production locked onto.
# Inspect with: SELECT hook_anchor, COUNT(*) FROM policy_log WHERE session_id=... GROUP
# BY 1 ORDER BY 2 DESC.
LOCK_TERMS = re.compile(
    r"\b(grounded continuous evaluation|gce|monte carlo|reward hack)\b", re.I
)

# explore-intent predicate — fires for turns whose user_text looks like "give me
# something else".
EXPLORE_PHRASES = (
    "something else",
    "what else",
    "other highlight",
    "anything else",
    "different",
)

# anchor-rotation threshold — rotate after N consecutive same anchors on same content.
MAX_CONSECUTIVE: int = 2

SESSIONS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db"
CORPUS_DB = "/Users/cyyang/GitHub/newsletter-assistant/data/corpus.db"

# %% tags=["imports"]
# Imports + workspace path setup.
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

from collections import Counter

from core.prompts import get_prompt
from eval.session_replays import SessionReplay, reclassify_intent, rotate_anchor, run_ab
from IPython.display import Markdown, display
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found at {SESSIONS_DB}"
assert Path(CORPUS_DB).exists(), f"corpus.db not found at {CORPUS_DB}"
assert os.environ.get("OPENAI_API_KEY"), "OPENAI_API_KEY not set"

# %% tags=["load"]
# Load the session + the single (fixed) prompt body.
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    corpus_db_path=Path(CORPUS_DB),
)
meta = replay.metadata()
prompt_body = get_prompt("main_agent", PROMPT_LABEL)
loaded_turns = replay.turns(limit=TURN_LIMIT)

input_anchors = [t.policy.hook_anchor for t in loaded_turns]
top_anchor, top_n = Counter(input_anchors).most_common(1)[0]
display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at[:19]}`)  \n"
        f"**Recorded with prompt:** `{meta.main_agent_prompt_label}` (held fixed "
        "across branches)  \n"
        f"**Loaded turns:** {len(loaded_turns)}  \n"
        f"**Production policy_log anchor lock:** {top_n}/{len(input_anchors)} "
        f"({top_n/len(input_anchors):.0%}) — `{top_anchor[:70]}…`  \n"
        f"**Lock-rate probe:** `{LOCK_TERMS.pattern}`"
    )
)

# %% tags=["adapter"]
# LLM adapter.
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


# %% tags=["fire"]
# Three branches. Same prompt across all; different override stacks.
explore_override = reclassify_intent(
    predicate=lambda t: any(p in t.user_text.lower() for p in EXPLORE_PHRASES),
    # closest existing intent; swap when 'explore' lands as a real class
    new_intent="applicability",
)
rotation_override = rotate_anchor(max_consecutive=MAX_CONSECUTIVE)

branches: dict[str, tuple] = {
    "baseline": (),
    "explore_intent": (explore_override,),
    "anchor_rotation": (rotation_override,),
}

# Compose-after diagnostic — what does each override change about the assembled turns?
branch_anchor_top: dict[str, int] = {}
for label, ovs in branches.items():
    turns = list(loaded_turns)
    for ov in ovs:
        turns = ov(turns)
    anchors = [t.policy.hook_anchor for t in turns]
    top, n = Counter(anchors).most_common(1)[0]
    distinct = len({a for a in anchors if a})
    branch_anchor_top[label] = n
    print(
        f"  {label:>16}: top-anchor recurrence {n}/{len(anchors)} "
        f"({n/len(anchors):.0%}), distinct anchors = {distinct}"
    )

# Sanity-check: overrides must actually change the policy distribution vs baseline. If
# an override fires zero times, the predicate is wrong or the symptom isn't in this
# session.
for label in ("explore_intent", "anchor_rotation"):
    assert branch_anchor_top[label] != branch_anchor_top["baseline"], (
        f"{label!r} did not change anchor distribution — predicate matched 0 turns. "
        "Adjust EXPLORE_PHRASES / MAX_CONSECUTIVE or pick a session that exhibits the "
        "symptom."
    )

# %% [markdown]
# ## Run all three branches
#
# Each branch reuses the SAME prompt body — variation comes only from the
# override stack. 21 turns × 3 branches ≈ 63 calls.

# %% tags=["fire"]
results: dict[str, object] = {}
for label, ovs in branches.items():
    print(f"running {label}...")
    results[label] = await run_ab(
        replay,
        {PROMPT_LABEL: prompt_body},
        invoke=invoke,
        limit=TURN_LIMIT,
        overrides=ovs,
    )
print("done.")


# %% [markdown]
# ## Lock-rate metric
#
# Compares the % of replay responses (per branch) that mention any of
# the `LOCK_TERMS`. Production recorded responses are also scored so
# you have a real-world reference.


# %% tags=["score"]
def lock_rate(strings):
    return sum(1 for s in strings if LOCK_TERMS.search(s or "")) / max(1, len(strings))


recorded = [t.recorded_response for t in results["baseline"].turns]
print(f"{'branch':>18}  {'lock_rate':>10}  {'Δ vs recorded':>16}")
rec_rate = lock_rate(recorded)
print(f"{'recorded (live)':>18}  {rec_rate:>10.0%}  {'-':>16}")
for label, res in results.items():
    responses = [t.responses[PROMPT_LABEL] for t in res.turns]
    rate = lock_rate(responses)
    delta = rate - rec_rate
    print(f"{label:>18}  {rate:>10.0%}  {delta:>+16.0%}")

# %% tags=["render"]
# Per-turn opening fingerprints — visual diagnostic for whether the
# override broke the response monotony.
print(f"{'#':>3}  user_text (first 6 words)")
print(
    f"     {'recorded':<28} {'baseline':<28} {'explore_intent':<28} "
    f"{'anchor_rotation':<28}"
)
for i, t0 in enumerate(results["baseline"].turns):
    user_short = " ".join(t0.user_text.split()[:6])
    cols = []
    for branch in ("recorded", "baseline", "explore_intent", "anchor_rotation"):
        if branch == "recorded":
            text = t0.recorded_response
        else:
            text = results[branch].turns[i].responses[PROMPT_LABEL]
        cols.append((" ".join(text.split()[:5])[:28]).ljust(28))
    print(f"{i:>3}  {user_short[:30]:<30}")
    print(f"     {cols[0]} {cols[1]} {cols[2]} {cols[3]}")

# %% [markdown] tags=["act"]
# ## How to act on the result
#
# - **anchor_rotation drops lock-rate substantially** → the fix is in
#   `select_response_policy`. Add anchor rotation / decay logic in
#   `packages/core/src/core/prompts/composers.py` and ship it.
# - **explore_intent drops lock-rate but rotation doesn't** → the fix
#   is in the intent classifier (`agent.memory.intent_classifier`). Add
#   `explore` as a recognised intent + an `_RULES` entry that doesn't
#   anchor on the dominant Topic Card attribute.
# - **Neither helps** → the lock lives in the LLM's contextual
#   attractor, not the policy directive. Look at prompt-level fixes
#   (e.g. `main_agent/<vN>.md` instructions to vary opening) and use
#   `ab_prompt__session.ipynb` instead.
#
# When the winning override class is identified, lift the equivalent
# logic into production: `reclassify_intent` becomes a new intent class
# label or a classifier fine-tune; `rotate_anchor` becomes a stateful
# policy rule that tracks anchor history per `(session_id, content_id)`.
