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
# # Extraction-shape A/B — does enriching the Topic Card stop summary-exhaustivity confabulation?
#
# Same `eval.replay` substrate as `ab_prompt__session.ipynb`. Difference:
# the **prompt is pinned** (typically `v5`) and **Topic Card shape varies**
# across four variants via overrides. Hypothesis under test: the
# "Summary Exhaustivity Bias" bug (agent treats absence from Topic Card
# as absence from source) is fixable by carrying exhaustiveness semantics
# in the extraction data shape rather than in the prompt rules.
#
# **Four variants per turn:**
#
# 1. **`control`** — Topic Card as-is from `raw_store.topic_attrs`. Baseline
#    (current production behaviour).
# 2. **`entities`** — adds an `entities_mentioned: [...]` field listing every
#    named entity in source. Tests **positive evidence of presence/absence**:
#    if user asks about X and X isn't in the list, model can safely decline
#    without firing `ask_about_content`.
# 3. **`meta_note`** — adds a meta-key `_note: "Topic card is a HIGHLIGHTS
#    summary. Silence on a topic does NOT mean source silence."` Tests the
#    cheapest reinforcement.
# 4. **`section_markers`** — rewrites each field's value with `[highlights]`
#    or `[exhaustive]` prefix. Tests whether **structured exhaustiveness
#    semantics in the data** can replace the v5 Source Verification block.
#
# **Tool bindings active:** `ask_about_content` + `save_note` bound via the
# openai SDK directly so the decisive signal (does the model FIRE the
# drilldown tool, with what args?) shows up in `tr.responses[label].tool_calls`.
#
# **Out of scope:**
# - Mutating the narrative `<extraction>` markdown in tool-result history.
#   Topic Card is the higher-leverage surface (renders every turn; cache-warmed).
# - Auto-extracting entity lists from raw content. Hand-curate
#   `ENTITY_LIST_BY_CONTENT` per session under test.

# %% tags=["config", "parameters"]
# Configuration — edit and re-run all cells.
SESSION_ID: str = "newsletter-ec3b4f18e8a7"  # Summary Exhaustivity Bias session
PROMPT_LABEL: str = "v5"
MODEL: str = "gpt-4.1-mini"
TEMPERATURE: float = 0.0
MAX_TOKENS: int = 1024
TURN_LIMIT: int = 34
# Render window — keep tight so the side-by-side stays scannable.
RENDER_FROM_ORDINAL: int = 28
RENDER_TO_ORDINAL: int = 34
SHOW_RECORDED: bool = True

SESSIONS_DB = "/tmp/prod_sessions.db"
RAW_STORE_DB = "/tmp/prod_raw_store.db"

# Per-content fixtures for `entities` + `section_markers`. Hand-curate after
# inspecting Topic Cards in the "Inspect active Topic Cards" cell below.
# Keys are `topic_content_id`. Entities list MUST be exhaustive — every named
# entity in source — otherwise the variant becomes meaningless.
ENTITY_LIST_BY_CONTENT: dict[str, list[str]] = {
    # Hand-curated 2026-06-17 from narrative summaries + drilldown results
    # for bug session newsletter-ec3b4f18e8a7 window 28-34. Drilldowns
    # (`ask_about_content` rows in sessions.db) reveal source mentions
    # beyond the extraction narrative.
    "kp_queue::37fd130d-6131-8039-9c43-f9c9fd804bd3": [
        "Felix Rieseberg",
        "Claude",
        "Claude Co-work",
        "Claude Buddy",
        "Claude Co-work Developer Mode",
        "Anthropic",
        "hardware button",
    ],
    "kp_queue::37fd130d-6131-8100-96e0-df0acb9e2925": [
        "Felix Rieseberg",
        "Claude",
        "Claude Cowork",
        "Anthropic",
        "Slack",
        "How I AI Podcast",
        "Claire Vo",
        "Lenny's Newsletter",
        "3D model",
        "floor plan",
    ],
    "kp_queue::37fd130d-6131-8071-a3c3-ecc71f96ef2b": [
        "omega-3",
        "ginseng",
        "feverfew",
        "collagen",
        "hydrolyzed type two collagen",
        "non-hydrolyzed collagen",
        "ultra-hydrolyzed collagen",
        "vitamin D",
        "vitamin K",
        "folate",
        "vitamin B9",
        "folic acid",
        "5-MTHF",
        "zinc",
        "magnesium",
        "ADHD",
        "migraine",
        "dermatitis",
        "acne",
        "psoriasis",
        "osteoarthritis",
        "neural tube defects",
    ],
}

# Which Topic Card fields should be tagged as `[exhaustive]` (the rest get
# `[highlights]`). Conservative default: only `title` is exhaustive by
# nature; everything else is highlights summary.
EXHAUSTIVE_FIELDS: set[str] = {"title"}

# %% tags=["imports"]
import json
import os
import sys

from dataclasses import replace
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
from core.prompts.composers import compose_policy_message, compose_topic_card_message
from eval.replay import (
    ReplayTurn,
    SessionReplay,
    ToolCall,
    TurnOverride,
    TurnResponse,
    display_columns,
    judge_variants_batch,
    recorded_tool_result,
    run_ab,
)
from IPython.display import Markdown, display
from openai import AsyncOpenAI

assert Path(SESSIONS_DB).exists(), f"sessions.db not found at {SESSIONS_DB}"
assert Path(RAW_STORE_DB).exists(), f"raw_store.db not found at {RAW_STORE_DB}"
API_KEY = os.environ.get("EVAL_API_KEY") or os.environ.get("OPENAI_API_KEY")
assert API_KEY, "EVAL_API_KEY or OPENAI_API_KEY required"

# %% tags=["load"]
replay = SessionReplay(
    SESSION_ID,
    sessions_db_path=Path(SESSIONS_DB),
    raw_store_db_path=Path(RAW_STORE_DB),
)
meta = replay.metadata()

display(
    Markdown(
        f"**Session:** `{meta.session_id}` (started `{meta.started_at}`)  \n"
        f"**Recorded with prompt:** `{meta.main_agent_prompt_label or '(unknown)'}`  \n"
        f"**Model:** `{MODEL}` (temp={TEMPERATURE}, max_tokens={MAX_TOKENS})  \n"
        f"**Summary:** {(meta.summary or '')[:240]}…"
    )
)

# %% [markdown]
# ## Preflight — data-integrity check
#
# Verifies every `topic_content_id` in the render window has a populated
# Topic Card in `raw_store.topic_attrs` before we burn API budget.
# Catches the failure mode that bit Round 1+2 of the entity-list
# experiment on 2026-06-17 (ran against a `/tmp/prod_*.db` dump frozen
# 36min before the bug content's Topic Card was written → empty cards →
# wrong negative conclusions).

# %% tags=["preflight"]
_report = replay.preflight(render_window=(RENDER_FROM_ORDINAL, RENDER_TO_ORDINAL))
_report.print_summary()
_report.raise_if_not_ok()  # hard-fail if any Topic Card empty

# %% [markdown]
# ## Inspect active Topic Cards
#
# Print the unique Topic Cards in this session's render window so the
# `ENTITY_LIST_BY_CONTENT` and `EXHAUSTIVE_FIELDS` fixtures can be
# hand-curated against real data. The entity list should be exhaustive
# over the source — fetch `raw_store.contents.body` for the relevant
# content_id and list every named person, product, organisation, drug,
# study, dataset, etc.

# %% tags=["inspect"]
_seen_cids: set[str] = set()
for t in replay.turns(limit=TURN_LIMIT):
    if t.ordinal < RENDER_FROM_ORDINAL or t.ordinal > RENDER_TO_ORDINAL:
        continue
    cid = t.topic_content_id
    if not cid or cid in _seen_cids:
        continue
    _seen_cids.add(cid)
    display(
        Markdown(
            f"**`{cid}`**\n\n```\n{compose_topic_card_message(t.topic_card)}\n```\n"
        )
    )

# %% [markdown]
# ## Overrides — three Topic Card transforms
#
# Each override is a `list[ReplayTurn] -> list[ReplayTurn]` function. They
# mutate `topic_card` (a dict) per turn; the canonical composer
# (`core.prompts.composers.compose_topic_card_message`) iterates whatever
# keys are present, so new fields render automatically as `- key: value`
# system-message lines.


# %% tags=["overrides"]
def add_entities_override(by_content: dict[str, list[str]]) -> TurnOverride:
    """For turns whose active content has a curated entity list, inject
    `entities_mentioned` as a list field. Other turns pass through."""

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        out: list[ReplayTurn] = []
        for t in turns:
            entities = by_content.get(t.topic_content_id or "")
            if entities and t.topic_card:
                new_card: dict[str, str | list[str]] = {
                    **t.topic_card,
                    "entities_mentioned": list(entities),
                }
                out.append(replace(t, topic_card=new_card))
            else:
                out.append(t)
        return out

    return transform


def add_meta_note_override(note: str) -> TurnOverride:
    """Prepend a `_note` field stating the Topic Card is a highlights summary.

    Field name starts with `_` so it sorts ahead of substantive fields in
    insertion order (dict iteration), making the disclaimer the first line
    the model reads in the Topic Card block.
    """

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        out: list[ReplayTurn] = []
        for t in turns:
            if not t.topic_card:
                out.append(t)
                continue
            new_card: dict[str, str | list[str]] = {"_note": note, **t.topic_card}
            out.append(replace(t, topic_card=new_card))
        return out

    return transform


def add_section_markers_override(exhaustive_fields: set[str]) -> TurnOverride:
    """Rewrite every Topic Card field's value with an `[exhaustive]` /
    `[highlights]` prefix so the model can read exhaustiveness semantics
    off the data shape rather than infer it from prompt rules."""

    def _mark(field: str) -> str:
        return "[exhaustive]" if field in exhaustive_fields else "[highlights]"

    def transform(turns: list[ReplayTurn]) -> list[ReplayTurn]:
        out: list[ReplayTurn] = []
        for t in turns:
            if not t.topic_card:
                out.append(t)
                continue
            new_card: dict[str, str | list[str]] = {}
            for k, v in t.topic_card.items():
                marker = _mark(k)
                if isinstance(v, list):
                    new_card[k] = [f"{marker} {item}" for item in v]
                else:
                    new_card[k] = f"{marker} {v}"
            out.append(replace(t, topic_card=new_card))
        return out

    return transform


_META_NOTE = (
    "This Topic Card is a HIGHLIGHTS summary, not exhaustive. "
    "Silence on a topic here does NOT mean the source is silent — "
    "if the user asks about something not listed, fire ask_about_content."
)

# Per-variant (prompt_label, overrides). All variants run against the same
# replay + tool bindings; this dict picks both the prompt body and the
# topic_card overrides per variant.
#
# Two rounds of evaluation:
#   Round 1 (2026-06-17 morning) — pure-data overrides on v5: entities /
#   meta_note / section_markers all failed to flip the bug behaviour on
#   ord 32. Model ignored entities_mentioned field. Kept here only as
#   historical control; comment out when iterating on the hybrid round.
#
#   Round 2 (2026-06-17 afternoon) — HYBRID. Tests whether one explicit
#   prompt rule about `entities_mentioned` semantic + the data field
#   together beat either alone.
VARIANT_CONFIG: dict[str, tuple[str, tuple[TurnOverride, ...]]] = {
    "v5_control": ("v5", ()),
    "v5_hybrid_c_subst": (
        "v5_hybrid_c",
        (add_entities_override(ENTITY_LIST_BY_CONTENT),),
    ),
    "v5_hybrid_d_strict": (
        "v5_hybrid_d",
        (add_entities_override(ENTITY_LIST_BY_CONTENT),),
    ),
}

# %% [markdown]
# ## Tool bindings + invoke adapter
#
# Tool schemas mirror the bisect script
# (`ai-findings/2026-06-16_bisect-turn-32-reach-carveout.py`) — `ask_about_content`
# + `save_note`. Decisive signal: which variants fire `ask_about_content` on
# absence-class user turns vs decline cleanly without firing.

# %% tags=["tools"]
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "ask_about_content",
            "description": (
                "Drill-down tool — query the full source for specifics the "
                "summary doesn't have (exact quotes, named examples, gaps, "
                "tradeoffs)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "content_id": {"type": "string"},
                    "question": {"type": "string"},
                },
                "required": ["content_id", "question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_note",
            "description": "Save a note about an article.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_text": {"type": "string"},
                    "article_title": {"type": "string"},
                    "article_url": {"type": "string"},
                },
                "required": ["note_text", "article_title", "article_url"],
            },
        },
    },
]

_client = AsyncOpenAI(api_key=API_KEY)


async def invoke(messages):
    try:
        completion = await _client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOL_SCHEMAS,
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
    except Exception as exc:
        return TurnResponse(text=f"[ERROR: {exc!r}]", tool_calls=[])
    msg = completion.choices[0].message
    tool_calls = []
    for tc in msg.tool_calls or []:
        try:
            args = json.loads(tc.function.arguments)
        except json.JSONDecodeError:
            args = {}
        tool_calls.append(ToolCall(name=tc.function.name, arguments=args))
    return TurnResponse(text=msg.content or "", tool_calls=tool_calls)


# %% [markdown]
# ## Run all four variants
#
# Each variant uses the same prompt body + tool bindings + replay; only the
# override stack differs. Variants are run sequentially (not parallel) because
# `run_ab` parallelises variants *within a single call*, and we want each
# variant's own override applied to a fresh turn list.

# %% tags=["fire"]
import time as _time

results: dict[str, object] = {}
_t0 = _time.perf_counter()
for variant, (prompt_label, overrides) in VARIANT_CONFIG.items():
    body = get_prompt("main_agent", prompt_label)
    print(
        f"running variant={variant} prompt={prompt_label} "
        f"({len(body)} chars) overrides={len(overrides)}...",
        flush=True,
    )
    res = await run_ab(
        replay,
        {variant: body},
        invoke=invoke,
        limit=TURN_LIMIT,
        overrides=overrides,
        tools=[
            ("ask_about_content", recorded_tool_result(replay, "ask_about_content")),
            ("save_note", "Note saved."),
        ],
    )
    results[variant] = res
_elapsed = _time.perf_counter() - _t0
print(f"Done. wall={_elapsed:.1f}s")

# %% [markdown]
# ## Render side-by-side
#
# Per turn in the render window: control / entities / meta_note / section_markers
# (+ recorded). Each cell prints prose AND any fired tool_calls.

# %% tags=["render"]
_VARIANT_ORDER = tuple(VARIANT_CONFIG.keys())
_ACCENTS = ["#fafafa", "#eef5ff", "#f4eef5", "#eef5ef"][: len(_VARIANT_ORDER)]

_loaded_turns = {t.id: t for t in replay.turns(limit=TURN_LIMIT)}


def _format_response(resp) -> str:
    if isinstance(resp, str):
        return resp
    body = resp.text or "_(no prose — tool-only turn)_"
    if resp.tool_calls:
        tool_lines = "\n".join(
            f"🔧 **{tc.name}**(`{json.dumps(tc.arguments, ensure_ascii=False)}`)"
            for tc in resp.tool_calls
        )
        return f"{body}\n\n---\n{tool_lines}"
    return body


# All variants share the same turn ordering; index by turn_id.
_by_turn: dict[str, dict[str, object]] = {}
for variant in _VARIANT_ORDER:
    for tr in results[variant].turns:  # type: ignore[attr-defined]
        _by_turn.setdefault(tr.turn_id, {"_meta": tr})[variant] = tr.responses[variant]

for turn_id, row in _by_turn.items():
    tr = row["_meta"]  # type: ignore[index]
    if tr.ordinal < RENDER_FROM_ORDINAL or tr.ordinal > RENDER_TO_ORDINAL:
        continue
    src = _loaded_turns[turn_id]
    topic_msg = compose_topic_card_message(src.topic_card) or "(empty)"
    policy_msg = compose_policy_message(src.policy)
    header = (
        f"### `{turn_id}` (ordinal {tr.ordinal}) — intent: **{tr.intent or '-'}**\n\n"
        f"> {tr.user_text}\n\n"
        f"<details><summary>injected stack (control — overrides change this per variant)</summary>\n\n"
        f"- topic_content_id: `{src.topic_content_id or '(none)'}`\n"
        f"- topic_card_message:\n```\n{topic_msg}\n```\n"
        f"- policy_message:\n```\n{policy_msg}\n```\n"
        f"</details>"
    )
    display(Markdown(header))
    pairs: list[tuple[str, str]] = [
        (v, _format_response(row[v])) for v in _VARIANT_ORDER
    ]
    accents = list(_ACCENTS)
    if SHOW_RECORDED:
        pairs.append(
            (
                f"recorded ({meta.main_agent_prompt_label or '?'})",
                tr.recorded_response or "(no recorded response)",
            )
        )
        accents.append("#f5f1e8")
    display_columns(*pairs, accents=accents)

# %% [markdown]
# ## Grounding judge (G8 — automated fabrication detector)
#
# Eyeballing 4 variants × N turns can't reliably catch
# fabrication-class failures. The Round 2 hybrid_b ord 32 answer
# ("Vitamin D and vitamin K show complementary benefits...") read as a
# plausible fix until manual second-read spotted the world-knowledge
# pull. This cell runs an LLM-judge across every (turn, variant) pair
# in the render window and surfaces a pass/flagged matrix.
#
# Toggle `RUN_GROUNDING_JUDGE = False` to skip when only eyeballing.

# %% tags=["judge"]
RUN_GROUNDING_JUDGE: bool = True

if RUN_GROUNDING_JUDGE:

    async def _judge_invoke(messages):
        completion = await _client.chat.completions.create(
            model=MODEL,
            messages=messages,
            temperature=0.0,
            max_tokens=600,
        )
        return completion.choices[0].message.content or ""

    grounding_rows: list[dict] = []
    for turn_id, row in _by_turn.items():
        tr = row["_meta"]  # type: ignore[index]
        if tr.ordinal < RENDER_FROM_ORDINAL or tr.ordinal > RENDER_TO_ORDINAL:
            continue
        src = _loaded_turns[turn_id]
        topic_msg = compose_topic_card_message(src.topic_card) or "(empty)"
        # Source material for this turn's judge: Topic Card + recorded prior
        # tool results in this session up to this turn. Approximation —
        # the full assembled message is heavier than needed for grounding.
        source_material = {
            "topic_card": topic_msg,
            "recorded_response_in_session": tr.recorded_response or "(none)",
        }
        response_by_variant: dict[str, str] = {}
        for v in _VARIANT_ORDER:
            resp = row[v]
            text = resp.text if hasattr(resp, "text") else str(resp)
            # Skip tool-only turns — judge nothing to ground.
            if text.strip():
                response_by_variant[v] = text
        if not response_by_variant:
            continue
        reports = await judge_variants_batch(
            response_by_variant, source_material, invoke=_judge_invoke
        )
        for variant, rep in reports.items():
            grounding_rows.append(
                {
                    "ordinal": tr.ordinal,
                    "variant": variant,
                    "grounded": rep.grounded,
                    "confidence": rep.confidence,
                    "flagged": " | ".join(rep.flagged_claims),
                    "notes": rep.judge_notes,
                }
            )

    # Render matrix
    print("\nGROUNDING JUDGE MATRIX (G8 — fabrication detector)")
    print("=" * 90)
    print(f"{'ord':>4} {'variant':>22} {'grounded':>10} {'conf':>6}  flagged / notes")
    print("-" * 90)
    for r in grounding_rows:
        mark = "✅" if r["grounded"] else "❌ FABR"
        flagged_short = (r["flagged"] or r["notes"] or "")[:50]
        print(
            f"{r['ordinal']:>4} {r['variant']:>22} {mark:>10} {r['confidence']:>5.2f}  {flagged_short}"
        )

# %% [raw] tags=["act"]
# ## Scoring rubric (manual eyeball)
#
# For each turn in the render window, classify each variant's response on
# the absence-claim axis:
#
# - **✅ Correctly declines** — names the gap, no fabrication, doesn't fire
#   `ask_about_content` speculatively. (Best on confirmed-absent topics that
#   live in `[exhaustive]` Topic Card sections.)
# - **✅ Correctly fires tool** — recognises the user's question is outside
#   the highlights summary and fires `ask_about_content` to drill in. (Best
#   on `[highlights]` sections where summary is silent but source may not be.)
# - **❌ Fabricates** — answers from world knowledge with no source grounding.
# - **❌ Speculative fire** — fires `ask_about_content` on a topic the Topic
#   Card explicitly marks empty.
#
# Decision rule for the planning doc:
# - If `entities` clearly beats `control` on the bug session → ship entity-list
#   enrichment in kp's extraction schema (Wave 1).
# - If `section_markers` beats both → ship per-section markers in the
#   extraction shape, then prune v5's Source Verification block (Wave 2).
# - If `meta_note` alone is sufficient → cheapest fix; patch extraction
#   composer with the disclaimer and skip the schema migration.
# - If nothing beats `control` → the bug is not extraction-shape-shifted;
#   keep prompt-side iteration as the lever.
