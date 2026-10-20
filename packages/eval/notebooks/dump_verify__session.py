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
# # Grounding-verifier replay over recorded prod calls (deterministic, no LLM)
#
# The **processing-axis workbench** for the `ask_about_content` grounding
# verifier. Loads every recorded verify call in a session from
# `sessions.db.core_llm_calls` (the numbered source the sub-agent saw + the
# `ContentAnswer` it returned), then re-runs the **production**
# `verify_grounding` / `classify_outcome` / `render_verified_reply` over each
# one — offline, deterministic, zero API cost.
#
# **Why this exists.** The verifier is code that runs *inside* the tool body.
# The live benchmark (`poe test-verifier`) re-calls the sub-agent per item, so
# it's slow, costs tokens, and moves under you between runs — you can't isolate
# a pure *processing* change (a boundary tweak, a normalisation) that way.
# Replaying recorded answers pins the LLM output and lets you see exactly which
# outcomes a `grounding.py` edit flips, against real production content —
# including the failures you're trying to fix.
#
# **How to test a change:** run this once (see current outcomes) → edit
# `packages/core/src/core/grounding.py` → re-run → watch outcomes flip.
# `git stash` gives you the before/after. The deterministic guarantees are
# locked in `tests/agent/test_grounding.py`; this is the eyeball-over-real-prod
# surface that unit fixtures can't be.
#
# **Sibling axes.** Prompt changes (the sub-agent *instruction*) go through
# `ab_subagent__turn.ipynb` (re-calls `core.llm.call`, needs an API key). This
# notebook is the LLM-free half — the recorded answer is the fixture.
#
# **Faithful:** imports the real production `verify_grounding` +
# `render_verified_reply`, and loads via the shared `sub_agent_lookup` /
# `session_store` readers — no forked verifier logic. The one recomputation is
# the per-statement *diagnostic trace* (which token missed which cited unit), which
# mirrors `verify_grounding`'s cited-join line; it explains the verdict but does
# not decide it (the verdict is read from the real `GroundingResult`).

# %% tags=["config", "parameters"]
# Configuration — edit and re-run all cells.
SESSION_ID: str = "newsletter-dac7acf6a509"
CALLER_NAME: str = "ask_about_content"  # verifier runs under this caller

# Point at a sessions.db snapshot carrying this session's core_llm_calls rows.
# Local data/sessions.db only has local-dev sessions — pull prod per the
# `act` cell at the bottom (mind the WAL: copy sessions.db-wal too, or today's
# rows will be missing).
SESSIONS_DB = "/tmp/prod_sessions.db"

RESULTS: dict = {}

# %% tags=["imports"]
# Imports + workspace path setup.
import html as _html
import re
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

for pkg in ("core", "knowledge", "eval", "agent"):
    src = (
        ROOT / "services" / "agent" / "src"
        if pkg == "agent"
        else ROOT / "packages" / pkg / "src"
    )
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

from core.grounding import ContentAnswer
from eval.grader_validation.verifier.lexical_baseline import (
    _entity_words,
    _hard_tokens,
    classify_outcome,
    render_verified_reply,
    verify_grounding,
)
from eval.session_replays import column_html
from IPython.display import HTML, Markdown, display
from knowledge.session_store import get_core_llm_calls

assert Path(
    SESSIONS_DB
).exists(), (
    f"sessions.db not found at {SESSIONS_DB} — see the `act` cell for the prod pull"
)

# %% tags=["load"]
# Load every recorded verify call for the session, parse source + answer.
_rows = get_core_llm_calls(
    SESSION_ID, caller_name=CALLER_NAME, db_path=Path(SESSIONS_DB)
)


def parse_units(numbered: str) -> list[str]:
    """Recover the citable-unit list from the `[i] text` numbered source that
    the sub-agent saw (the inverse of the tool's `"\\n".join(f"[{i}] {u}")`)."""
    parts = re.split(r"\[(\d+)\]\s", numbered)
    units = {int(parts[i]): parts[i + 1].strip() for i in range(1, len(parts) - 1, 2)}
    return [units[k] for k in sorted(units)]


def ask_text(instruction: str | None) -> str:
    """The user question is the `Question: ...` tail of the composed instruction."""
    if not instruction:
        return "(no instruction recorded)"
    m = re.search(r"Question:\s*(.+)\s*$", instruction, re.S)
    return (m.group(1) if m else instruction).strip()


_calls = [
    {
        "id": r.id,
        "ask": ask_text(r.instruction),
        "units": parse_units(r.content),
        "answer": ContentAnswer.model_validate_json(r.output),
        "duration_ms": r.duration_ms,
    }
    for r in _rows
    if r.schema_name == "ContentAnswer"  # verify path only (skips plain-mode rows)
]
display(
    Markdown(
        f"**Session:** `{SESSION_ID}`  \n"
        f"**Verify calls loaded:** {len(_calls)} "
        f"(of {len(_rows)} `{CALLER_NAME}` rows)  \n"
        f"**Source:** `{SESSIONS_DB}`"
    )
)

# %% tags=["adapter"]
# Per-statement diagnostic trace. Recomputes token/entity presence against the SAME
# markdown-stripped cited join production uses (see `verify_grounding`'s
# `cited = re.sub(r"[_*]"," ", ...)` line in grounding.py) — diagnostic only; the
# grounded/ungrounded verdict itself is read from the real GroundingResult.
_MD = re.compile(r"[_*]")


def statement_trace(statement, units, grounded: bool) -> dict:
    cited = _MD.sub(" ", " ".join(units[i] for i in statement.cited_indices)).lower()
    return {
        "text": statement.text,
        "grounded": grounded,
        "cited": list(statement.cited_indices),
        "missing_entities": [
            w for w in _entity_words(statement.text) if w.lower() not in cited
        ],
        "missing_tokens": [
            t for t in _hard_tokens(statement.text) if t.lower() not in cited
        ],
    }


# %% tags=["fire"]
# Run the production verifier over each recorded answer. No LLM.
for c in _calls:
    res = verify_grounding(c["answer"], c["units"])
    grounded_set = {id(x) for x in res.grounded_statements}
    RESULTS[c["id"]] = {
        "ask": c["ask"],
        "outcome": classify_outcome(res),
        "spoken": render_verified_reply(c["answer"], res),
        "n_grounded": len(res.grounded_statements),
        "n_ungrounded": len(res.ungrounded_statements),
        "duration_ms": c["duration_ms"],
        "traces": [
            statement_trace(cl, c["units"], id(cl) in grounded_set)
            for cl in c["answer"].statements
        ],
    }
print(f"Replayed {len(RESULTS)} verify call(s) through production verify_grounding.")

# %% [markdown]
# ## Per-call outcomes + statement trace
#
# One card per recorded verify call: the question, the outcome the tool would
# speak (`grounded` / `hedge` / `refuse`), the actual spoken string, and a
# per-statement table. A red statement row names *what* failed the lexical check — the
# missing entity or number, against its cited units. That's where a markdown /
# boundary / under-citation cause shows itself.

# %% tags=["render"]
_BADGE = {"grounded": "#2e7d32", "hedge": "#b8860b", "refuse": "#c83030"}


def _trace_rows(traces: list[dict]) -> str:
    out = []
    for t in traces:
        mark = "✅" if t["grounded"] else "❌"
        gap = ""
        if not t["grounded"]:
            bits = []
            if t["missing_entities"]:
                bits.append("names: " + ", ".join(t["missing_entities"]))
            if t["missing_tokens"]:
                bits.append("figures: " + ", ".join(t["missing_tokens"]))
            gap = (
                f'<span style="color:#c83030;"> — missing {"; ".join(bits)}</span>'
                if bits
                else '<span style="color:#c83030;"> — no checkable token</span>'
            )
        out.append(
            f'<tr><td style="vertical-align:top;padding:2px 6px;">{mark}</td>'
            f'<td style="padding:2px 6px;font-size:0.85em;">'
            f'cite {t["cited"]}: {_html.escape(t["text"][:140])}{gap}</td></tr>'
        )
    return "<table style='border-collapse:collapse;'>" + "".join(out) + "</table>"


for cid, r in RESULTS.items():
    badge = _BADGE[r["outcome"]]
    dur = f"{r['duration_ms'] / 1000:.1f}s" if r["duration_ms"] else "n/a"
    body = (
        f'<div style="margin:0.3em 0;"><b>id {cid}</b> · <span '
        f'style="background:{badge};color:#fff;padding:1px 7px;border-radius:3px;">'
        f'{r["outcome"].upper()}</span> · {r["n_grounded"]}✓ / {r["n_ungrounded"]}✗ · '
        f"sub-agent {dur}</div>"
        '<div style="font-size:0.9em;margin:0.2em 0;"><b>Q:</b> '
        f'{_html.escape(r["ask"][:200])}</div>'
        '<div style="font-size:0.9em;background:#f6f6f6;padding:4px 8px;'
        "border-radius:3px;"
        f'margin:0.2em 0;"><b>spoken:</b> {_html.escape(r["spoken"][:300])}</div>'
        f'{_trace_rows(r["traces"])}'
    )
    display(HTML(column_html(f"call {cid}", body, accent="#fafafa")))

# %% tags=["score"]
# Outcome mix across the session — the eyeball soak. A high hedge/refuse share
# on answerable questions is over-refusal; drill into the red statement rows above
# for the cause (markdown, boundary, under-citation).
from collections import Counter

_mix = Counter(r["outcome"] for r in RESULTS.values())
_n = len(RESULTS) or 1
display(
    Markdown(
        "| outcome | count | share |\n|---|---|---|\n"
        + "\n".join(
            f"| {o} | {_mix.get(o, 0)} | {_mix.get(o, 0) / _n:.0%} |"
            for o in ("grounded", "hedge", "refuse")
        )
    )
)

# %% [markdown] tags=["act"]
# ## Reusing this notebook
#
# - **Test a processing change:** edit `packages/core/src/core/grounding.py`
#   → re-run cells from `fire` down → watch outcomes flip. `git stash` toggles
#   before/after. Testing a *prompt* change instead? Use `ab_subagent__turn.ipynb`
#   (re-calls the sub-agent).
# - **Another session:** set `SESSION_ID`, re-run from `load`.
# - **Pull a prod snapshot** (local `data/sessions.db` has only local-dev sessions):
#
#   ```bash
#   # WAL matters — today's rows sit in sessions.db-wal until checkpointed.
#   scp hcloud:'~/newsletter-assistant/data/sessions.db*' /tmp/
#   # then set SESSIONS_DB = "/tmp/sessions.db"  (sqlite merges the WAL on open)
#   ```
#
# - The `traces` in `RESULTS` are the artefact — copy a red statement's cited units
#   out of the source to confirm a suspected false-reject by hand.
