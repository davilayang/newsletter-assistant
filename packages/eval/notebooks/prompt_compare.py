"""Marimo workbench: side-by-side compare of `main_agent` prompt versions.

Run:
    uv run marimo edit packages/eval/notebooks/prompt_compare.py

Scope: tests prompt *behaviour* on synthetic single-turn scenarios.
Not a benchmark — no automated scoring, no production traffic. The
purpose is the eyeball pass + optional LLM-judge pass that backs
the lens-deprecation v3 decision (personal-knowledge-OS ADR-014,
handover `2026-05-26_lens-deprecation-execution-handover.md`).

Falsification criteria are declared in the final cell. Workbench
output is not auto-saved; copy decisions into the ADR / playbook.

Marimo conventions:
- Cells communicate via globals declared in function parameters +
  returned at the end. Leading-underscore names are cell-local and
  cannot be referenced by other cells.
- Mutations stay inside the cell that defines the variable.
- The last expression of each cell is the displayed output.
"""

import marimo

__generated_with = "0.23.8"
app = marimo.App(width="medium")


@app.cell
def _():
    import asyncio
    import os
    import sys
    from pathlib import Path

    import marimo as mo

    _NOTEBOOK = Path(__file__).resolve()
    ROOT = _NOTEBOOK.parents[3]
    for _pkg in ("core", "knowledge"):
        _src = ROOT / "packages" / _pkg / "src"
        if str(_src) not in sys.path:
            sys.path.insert(0, str(_src))

    from core.prompts import get_prompt
    from knowledge.user_store import get_profile_card
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    return (
        ChatOpenAI,
        HumanMessage,
        Path,
        ROOT,
        SystemMessage,
        asyncio,
        get_profile_card,
        get_prompt,
        mo,
        os,
    )


@app.cell
def _(ROOT, get_prompt, mo):
    _PROMPT_DIR = ROOT / "packages" / "core" / "src" / "core" / "prompts" / "main_agent"
    _CANDIDATES = ["v1", "v2", "v3"]

    prompts: dict[str, str] = {}
    _missing: list[str] = []
    for _label in _CANDIDATES:
        if (_PROMPT_DIR / f"{_label}.md").exists():
            prompts[_label] = get_prompt("main_agent", _label)
        else:
            _missing.append(_label)

    mo.md(
        f"**Loaded prompts:** {', '.join(prompts.keys()) or '(none)'}  \n"
        f"**Missing (skipped):** {', '.join(_missing) or '(none)'}  \n"
        f"Prompt dir: `{_PROMPT_DIR}`"
    )
    return (prompts,)


@app.cell
def _(Path, get_profile_card, mo):
    _PRIMARY_DB = Path("/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db")
    _from_db: dict[str, str] = {}
    if _PRIMARY_DB.exists():
        _from_db = get_profile_card(user_subject="user", db_path=_PRIMARY_DB)

    if _from_db:
        profile_card = _from_db
        profile_source = f"production ({_PRIMARY_DB})"
    else:
        profile_card = {
            "role": "Data Scientist and Data Engineer at Apolitical",
            "project": (
                "Personal Knowledge OS (voice-first Thinking Partner) and "
                "Apolitical data platform engineering"
            ),
            "expertise": (
                "dbt, Airflow, BigQuery, GCP, Claude Code agent orchestration, "
                "and voice-agent memory architecture"
            ),
            "curiosity": (
                "Production-grade agent workflows, advanced memory architectures, "
                "applied memory research, and context engineering"
            ),
            "preference": (
                "Terse, evidence-based, production-grade responses with explicit "
                "rationale, failure signals, and critical challenge"
            ),
        }
        profile_source = "synthesised fallback (production DB empty or missing)"

    _rendered = "\n".join(f"- **{_k}:** {_v}" for _k, _v in profile_card.items())
    mo.md(f"**Profile Card source:** {profile_source}\n\n{_rendered}")
    return (profile_card,)


@app.cell
def _(mo):
    SCENARIOS: list[dict[str, str]] = [
        {
            "id": "applicability_rag_enterprise",
            "bearing": "high",
            "user_turn": (
                "Just finished reading the RAG-in-enterprise piece. How does this "
                "land for someone building data pipelines all day?"
            ),
        },
        {
            "id": "applicability_voice_agent_memory",
            "bearing": "high",
            "user_turn": (
                "I'm working on memory architecture for a voice agent. The Andrej "
                "talk on context engineering — what should I take from it?"
            ),
        },
        {
            "id": "applicability_dbt_lineage",
            "bearing": "high",
            "user_turn": (
                "The dbt-lineage article — does any of this transfer to what we "
                "run at work?"
            ),
        },
        {
            "id": "next_move_research_panel",
            "bearing": "high",
            "user_turn": (
                "This LlamaParse idea is interesting. Could I try it on something "
                "I'm working on?"
            ),
        },
        {
            "id": "tie_back_prior_reading",
            "bearing": "high",
            "user_turn": (
                "Wait, didn't I read something else about agentic search last "
                "week? How do these connect?"
            ),
        },
        {
            "id": "mechanism_focused",
            "bearing": "mid",
            "user_turn": (
                "What's the actual mechanism the author proposes for retrieval "
                "re-ranking?"
            ),
        },
        {
            "id": "specific_quote_request",
            "bearing": "mid",
            "user_turn": (
                "What did Leonie actually say about the multi-query tradeoff? "
                "Quote her if you can."
            ),
        },
        {
            "id": "tension_request",
            "bearing": "mid",
            "user_turn": "Where do you think this argument is weakest?",
        },
        {
            "id": "focus_what_stuck",
            "bearing": "low",
            "user_turn": "What part of this should I actually remember?",
        },
        {
            "id": "focus_summary_lead",
            "bearing": "low",
            "user_turn": "Give me the headline of this piece in one sentence.",
        },
        {
            "id": "focus_named_people",
            "bearing": "low",
            "user_turn": "Who's actually in this episode — guest, host?",
        },
        {
            "id": "save_note_ambiguous",
            "bearing": "low",
            "user_turn": "Save a note on this one.",
        },
        {
            "id": "reach_cue",
            "bearing": "mid",
            "user_turn": "Quiz me on what I read about agentic search last month.",
        },
    ]

    mo.md(
        f"**{len(SCENARIOS)} scenarios loaded.** "
        f"High-bearing: {sum(1 for _s in SCENARIOS if _s['bearing'] == 'high')}, "
        f"mid: {sum(1 for _s in SCENARIOS if _s['bearing'] == 'mid')}, "
        f"low: {sum(1 for _s in SCENARIOS if _s['bearing'] == 'low')}."
    )
    return (SCENARIOS,)


@app.cell
def _(mo, profile_card):
    def compose_profile_card_message(card: dict[str, str]) -> str:
        """Mirror `services/agent/src/agent/memory/context.py:compose_profile_card_message`.

        Production injects the Profile Card as a separate system message
        after the main prompt; we reproduce that shape here.
        """
        _lines = ["User profile:"]
        for _attribute, _value in card.items():
            _lines.append(f"- {_attribute}: {_value}")
        return "\n".join(_lines)

    profile_block = compose_profile_card_message(profile_card)
    mo.md(
        "**Profile Card block (injected as second system message):**\n\n"
        f"```\n{profile_block}\n```"
    )
    return (profile_block,)


@app.cell
def _(ChatOpenAI, HumanMessage, SystemMessage, mo, os):
    _MODEL = "gpt-4.1-mini"
    _TEMPERATURE = 0.3
    _MAX_TOKENS = 600

    def _make_llm() -> ChatOpenAI:
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError(
                "OPENAI_API_KEY not set. Source the project .env before launching "
                "marimo: `set -a; source .env; set +a; uv run marimo edit "
                "packages/eval/notebooks/prompt_compare.py`."
            )
        return ChatOpenAI(
            model=_MODEL,
            temperature=_TEMPERATURE,
            max_completion_tokens=_MAX_TOKENS,
        )

    async def run_one(prompt_body: str, profile_block_text: str, user_turn: str) -> str:
        _llm = _make_llm()
        _messages = [
            SystemMessage(content=prompt_body),
            SystemMessage(content=profile_block_text),
            HumanMessage(content=user_turn),
        ]
        _result = await _llm.ainvoke(_messages)
        _text = (
            _result.content
            if isinstance(_result.content, str)
            else str(_result.content)
        )
        return _text.strip()

    async def run_matrix(
        prompts_map: dict[str, str],
        profile_block_text: str,
        scenarios: list[dict[str, str]],
    ) -> dict[tuple[str, str], str]:
        _out: dict[tuple[str, str], str] = {}
        for _scenario in scenarios:
            for _label, _body in prompts_map.items():
                _key = (_scenario["id"], _label)
                try:
                    _out[_key] = await run_one(
                        _body, profile_block_text, _scenario["user_turn"]
                    )
                except Exception as _exc:
                    _out[_key] = f"[ERROR: {_exc!r}]"
        return _out

    run_button = mo.ui.run_button(label="Run matrix (mid-tens of API calls)")
    run_button
    return run_button, run_matrix


@app.cell
def _(
    SCENARIOS: list[dict[str, str]],
    asyncio,
    mo,
    profile_block,
    prompts: dict[str, str],
    run_button,
    run_matrix,
):
    if run_button.value:
        results = asyncio.run(run_matrix(prompts, profile_block, SCENARIOS))
        _status = mo.md(f"**Done.** Ran {len(results)} (scenario × prompt) calls.")
    else:
        results = {}
        _status = mo.md("_(Click the run button above to populate results.)_")
    _status
    return (results,)


@app.cell
def _(SCENARIOS: list[dict[str, str]], mo, results):
    if results:
        scenario_picker = mo.ui.dropdown(
            options=[_s["id"] for _s in SCENARIOS],
            value=SCENARIOS[0]["id"],
            label="Scenario:",
        )
    else:
        scenario_picker = mo.md("_(Run the matrix first.)_")
    scenario_picker
    return (scenario_picker,)


@app.cell
def _(
    SCENARIOS: list[dict[str, str]],
    mo,
    prompts: dict[str, str],
    results,
    scenario_picker,
):
    if (
        not results
        or not hasattr(scenario_picker, "value")
        or scenario_picker.value is None
    ):
        _out = mo.md("_(No results to render yet.)_")
    else:
        _sid = scenario_picker.value
        _scenario = next(_s for _s in SCENARIOS if _s["id"] == _sid)
        _columns = []
        for _label in prompts.keys():
            _response = results.get((_sid, _label), "_(missing)_")
            _columns.append(
                mo.vstack(
                    [
                        mo.md(f"### {_label}"),
                        mo.md(f"```\n{_response}\n```"),
                    ]
                )
            )
        _out = mo.vstack(
            [
                mo.md(f"**Scenario: `{_sid}` (bearing: {_scenario['bearing']})**"),
                mo.md(f"> {_scenario['user_turn']}"),
                mo.hstack(_columns, gap=1, widths="equal"),
            ]
        )
    _out
    return


@app.cell
def _(mo):
    mo.md(
        r"""
    ## Falsification criteria (declare before judging)

    Per handover `2026-05-26_lens-deprecation-execution-handover.md` Step 4:

    | Outcome | Action |
    |---|---|
    | v3 visibly better than v2 on high-bearing scenarios | Ship v3 (Step 5) |
    | v2 ≈ v3 across the board | Personalization framing isn't the gap — ship v2, investigate further |
    | v1 ≈ v3 | Something else entirely is the issue — don't ship anything yet |

    Eyeball pass looks for:

    - **High-bearing scenarios:** v3 should connect to user's role/project/expertise without quoting the field names. v1 should over-quote (Bug #1 pattern). v2 should be flat / generic.
    - **Low-bearing scenarios:** v3 should NOT inject Profile Card framing. If it does, the "don't anchor every turn" instruction is being ignored.
    - **Banned vocabulary (all variants):** never say "extraction", "article", "content_id", or quote field names like `role=` aloud.
    """
    )
    return


if __name__ == "__main__":
    app.run()
