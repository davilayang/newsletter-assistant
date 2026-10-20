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
#     display_name: Python 3
#     language: python
#     name: python3
# ---

# %% [markdown]
# # Sub-agent instruction A/B (single content, multiple questions)
#
# A/B for the `instruction` body passed to `core.llm.call` from `ask_about_content` /
# `lookup_from_source` style tools. Loads one cached `contents.content_md` from
# `corpus.db`, fires N test questions through both instruction variants, and renders
# responses side by side.
#
# Use when changing the sub-agent's response shape contract (e.g. folding terse
# literal-fact bias + anti-hallucination phrasing into `ask_about_content`) and you want
# to eyeball whether the variant actually changes shape on the right questions without
# breaking the others.
#
# **Out-of-scope:** no scoring, no automated regression. Eyeball pass only.

# %%
# Configuration — edit and re-run all cells.
CONTENT_ID: str = "youtube::https://www.youtube.com/watch?v=zNIb2jEmGG8"

# Test questions — mix shapes deliberately:
#   literal     → should produce one short clause under variant B
#   synthesis   → should still produce a paragraph under both variants
#   not-in-src  → should produce the "I don't see that" string under B, may
#                 hallucinate under A
QUESTIONS: list[tuple[str, str]] = [
    ("literal", "Who is the speaker of this episode?"),
    ("literal", "Name one specific customer Microsoft Project Bonsai served."),
    ("synthesis", "What's the speaker's argument for foundation models in oil & gas?"),
    (
        "synthesis",
        "How do they frame reward hacking? What's the failure mode they describe?",
    ),
    ("not-in-src", "What did the speaker say about Anthropic's recent research?"),
]

INSTRUCTION_A_NAME = "current (ask_about_content prod)"
INSTRUCTION_A_TEMPLATE = (
    "Answer the following question about this article. "
    "Be specific and cite relevant parts from the text.\n\n"
    "Question: {question}"
)

INSTRUCTION_B_NAME = "proposed (dual-shape + anti-hallucination)"
INSTRUCTION_B_TEMPLATE = (
    "Answer the user's question about this article from the source only.\n\n"
    "Shape your reply to the question type:\n"
    "- Literal-fact questions (who / what year / what name / how many / which dataset) "
    "\u2192 one short clause. Name the thing, no preamble, no explanation.\n"
    "- Synthesis questions (explain / why / how does / trade-offs / gaps) "
    "\u2192 a focused paragraph. Be specific and cite relevant parts from the text.\n\n"
    'If the answer is not in the source, say "I don\'t see that in the content" \u2014 '
    "do not guess from prior knowledge.\n\n"
    "Question: {question}"
)

TEMPERATURE: float = 0.3
MAX_TOKENS: int = 1500

# %%
# Imports + workspace path setup (matches dump__turn.ipynb pattern).
import asyncio
import html as _html
import sys

from pathlib import Path

ROOT = Path.cwd().resolve()
while ROOT != ROOT.parent:
    py = ROOT / "pyproject.toml"
    if py.exists() and "[tool.uv.workspace]" in py.read_text():
        break
    ROOT = ROOT.parent
else:
    raise RuntimeError("Could not find workspace root from " + str(Path.cwd()))

for member in ("packages/core/src", "packages/knowledge/src", "packages/eval/src"):
    p = str(ROOT / member)
    if p not in sys.path:
        sys.path.insert(0, p)

from core.llm import call as llm_call
from IPython.display import HTML, display
from knowledge import store

# %%
# Load content_md from corpus.
row = store.get_content_by_id(CONTENT_ID)
if not row or not row.content_md:
    raise RuntimeError(f"content not found or empty: {CONTENT_ID}")

content_md = row.content_md
print(f"content_id : {CONTENT_ID}")
print(f"title      : {row.title}")
print(f"length     : {len(content_md):,} chars")
print(f"questions  : {len(QUESTIONS)}")


# %%
# Fire all (variant, question) pairs concurrently. 2 variants × N questions = 2N calls.
async def _run(variant_name: str, instruction: str, question: str):
    res = await llm_call(
        content=content_md,
        instruction=instruction,
        caller_name=f"workbench/ab_subagent/{variant_name}",
        temperature=TEMPERATURE,
        max_completion_tokens=MAX_TOKENS,
    )
    return res


async def _run_all():
    tasks = []
    for shape, q in QUESTIONS:
        a_instr = INSTRUCTION_A_TEMPLATE.format(question=q)
        b_instr = INSTRUCTION_B_TEMPLATE.format(question=q)
        tasks.append(_run("A", a_instr, q))
        tasks.append(_run("B", b_instr, q))
    results = await asyncio.gather(*tasks)
    # interleave back into per-question (A, B) pairs
    paired = []
    for i, (shape, q) in enumerate(QUESTIONS):
        paired.append((shape, q, results[2 * i], results[2 * i + 1]))
    return paired


paired = await _run_all()
for shape, q, a, b in paired:
    print(f"[{shape:10s}] {q[:70]}  → A={len(a.text):4d}ch / B={len(b.text):4d}ch")

# %%
# Side-by-side render. Two columns per question; row header shows shape + question.
_SHAPE_BG = {"literal": "#eef5e8", "synthesis": "#e8eef5", "not-in-src": "#f5ebe8"}


def _render(paired):
    out = [
        "<style>"
        ".abrow{margin:14px 0;border:1px solid #d0d4d9;border-radius:6px;"
        "overflow:hidden;}"
        ".abhead{padding:8px 12px;font-family:monospace;font-size:13px;"
        "border-bottom:1px solid #d0d4d9;}"
        ".abbody{display:grid;grid-template-columns:1fr 1fr;gap:0;}"
        ".abcol{padding:10px 14px;white-space:pre-wrap;font-size:13px;"
        "line-height:1.45;}"
        ".abcol+.abcol{border-left:1px solid #e3e6ea;}"
        ".abtag{display:inline-block;padding:1px 8px;border-radius:3px;font-size:11px;"
        "margin-right:8px;background:#222;color:#fff;}"
        ".abmeta{color:#7a7f86;font-size:11px;margin-top:6px;}"
        "</style>"
    ]
    out.append(
        "<div style='font-family:monospace;font-size:12px;color:#555;"
        "margin-bottom:10px;'>"
        f"A = <b>{_html.escape(INSTRUCTION_A_NAME)}</b> &nbsp;│&nbsp; "
        f"B = <b>{_html.escape(INSTRUCTION_B_NAME)}</b>"
        "</div>"
    )
    for shape, q, a, b in paired:
        bg = _SHAPE_BG.get(shape, "#f5f5f5")
        out.append(
            f"<div class='abrow'>"
            f"<div class='abhead' style='background:{bg};'>"
            f"<span class='abtag'>{_html.escape(shape)}</span>{_html.escape(q)}</div>"
            f"<div class='abbody'>"
            f"<div class='abcol'>{_html.escape(a.text)}"
            f"<div class='abmeta'>A — {len(a.text)} chars │ {a.duration_ms:.0f}ms │ "
            f"{a.model}</div></div>"
            f"<div class='abcol'>{_html.escape(b.text)}"
            f"<div class='abmeta'>B — {len(b.text)} chars │ {b.duration_ms:.0f}ms │ "
            f"{b.model}</div></div>"
            f"</div></div>"
        )
    return "".join(out)


display(HTML(_render(paired)))

# %% [markdown]
# ## What to look for
#
# Eyeball pass — there's no automated scoring here.
#
# | Question shape | Variant A (current) | Variant B (proposed) — pass if… |
# |---|---|---|
# | **literal** | Often a paragraph that buries the fact | One short clause naming the entity, no preamble |
# | **synthesis** | Focused paragraph | Same focused paragraph (B must not break this) |
# | **not-in-src** | Often hallucinates from prior knowledge | Returns the verbatim `"I don't see that in the content"` string |
#
# **Fail if** B answers a synthesis question with a single clause, or B answers a
# literal question with a paragraph — means the shape rubric isn't landing and the
# dual-shape contract is leaking the wrong way.
#
# ## Reusing
#
# - Swap `CONTENT_ID` for any cached row (`SELECT content_id FROM contents WHERE
#   content_md IS NOT NULL ORDER BY last_accessed_at DESC LIMIT 20`).
# - Add or replace questions in `QUESTIONS`. Keep the shape mix — a single shape doesn't
#   tell you whether the rubric generalises.
# - Edit `INSTRUCTION_B_TEMPLATE` to test a different proposal against the same A
#   baseline.
