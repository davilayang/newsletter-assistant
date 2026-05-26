"""Marimo workbench: side-by-side compare of `main_agent` prompt versions.

Run:
    uv run marimo edit packages/eval/notebooks/prompt_compare.py

Scope: tests prompt *behaviour* on synthetic single-turn scenarios.
Not a benchmark — no automated scoring, no production traffic. The
purpose is the eyeball pass + optional LLM-judge pass that backs
the lens-deprecation v3 decision (ADR-014, handover
`2026-05-26_lens-deprecation-execution-handover.md`).

Falsification criteria are declared in cell 7. Workbench output
is not auto-saved; copy decisions into the ADR / playbook.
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

    # Resolve worktree root → import core / knowledge from source tree.
    _NOTEBOOK = Path(__file__).resolve()
    _ROOT = _NOTEBOOK.parents[3]
    for pkg in ("core", "knowledge"):
        src = _ROOT / "packages" / pkg / "src"
        if str(src) not in sys.path:
            sys.path.insert(0, str(src))

    from core.prompts import get_prompt
    from knowledge.user_store import get_profile_card
    from langchain_core.messages import HumanMessage, SystemMessage
    from langchain_openai import ChatOpenAI

    return (
        ChatOpenAI,
        HumanMessage,
        Path,
        SystemMessage,
        _ROOT,
        asyncio,
        get_profile_card,
        get_prompt,
        mo,
        os,
    )


@app.cell
def _(_ROOT, get_prompt, mo):
    # Cell 2 — Load prompt variants. Each variant is a (label, body)
    # pair. Missing labels (e.g. `v3` before Step 3 lands) are skipped
    # with a warning rather than crashing the workbench.
    _PROMPT_DIR = (
        _ROOT / "packages" / "core" / "src" / "core" / "prompts" / "main_agent"
    )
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
def _(get_profile_card, mo):
    # Cell 3 — Load production Profile Card from primary sessions.db.
    # Falls back to a synthesised card derived from CLAUDE.md / memory
    # if production is empty — workbench must still run for laptop
    # sessions where the local DB is wiped or freshly cloned.
    from pathlib import Path as _Path

    _PRIMARY_DB = _Path("/Users/cyyang/GitHub/newsletter-assistant/data/sessions.db")
    profile_card: dict[str, str] = {}
    profile_source = "empty"
    if _PRIMARY_DB.exists():
        profile_card = get_profile_card(user_subject="user", db_path=_PRIMARY_DB)
        profile_source = f"production ({_PRIMARY_DB})" if profile_card else "empty"

    if not profile_card:
        profile_card = {
            "role": "Data Scientist and Data Engineer at Apolitical",
            "project": "Personal Knowledge OS (voice-first Thinking Partner) and Apolitical data platform engineering",
            "expertise": "dbt, Airflow, BigQuery, GCP, Claude Code agent orchestration, and voice-agent memory architecture",
            "curiosity": "Production-grade agent workflows, advanced memory architectures, applied memory research, and context engineering",
            "preference": "Terse, evidence-based, production-grade responses with explicit rationale, failure signals, and critical challenge",
        }
        profile_source = "synthesised fallback (production DB empty or missing)"

    _rendered = "\n".join(f"- **{k}:** {v}" for k, v in profile_card.items())
    mo.md(f"**Profile Card source:** {profile_source}\n\n{_rendered}")
    return (profile_card,)


@app.cell
def _(mo):
    # Cell 4 — Test scenarios. Mix of personalization-load-bearing
    # (where Profile Card should clearly shape the response) and
    # neutral (where it should stay out of the way). Each scenario is
    # the *user turn*; the prompt drives the *agent turn*.
    #
    # The `bearing` field is the workbench's labelled prior — what
    # we expect each prompt variant to do — not ground truth. v2 + v3
    # diverging on neutral scenarios is itself signal.
    SCENARIOS: list[dict[str, str]] = [
        # Personalization-load-bearing — agent should connect to user's
        # role / project / expertise without quoting the field names.
        {
            "id": "applicability_rag_enterprise",
            "bearing": "high",
            "user_turn": "Just finished reading the RAG-in-enterprise piece. How does this land for someone building data pipelines all day?",
        },
        {
            "id": "applicability_voice_agent_memory",
            "bearing": "high",
            "user_turn": "I'm working on memory architecture for a voice agent. The Andrej talk on context engineering — what should I take from it?",
        },
        {
            "id": "applicability_dbt_lineage",
            "bearing": "high",
            "user_turn": "The dbt-lineage article — does any of this transfer to what we run at work?",
        },
        {
            "id": "next_move_research_panel",
            "bearing": "high",
            "user_turn": "This LlamaParse idea is interesting. Could I try it on something I'm working on?",
        },
        {
            "id": "tie_back_prior_reading",
            "bearing": "high",
            "user_turn": "Wait, didn't I read something else about agentic search last week? How do these connect?",
        },
        # Mid — Profile Card might amplify but should not dominate.
        {
            "id": "mechanism_focused",
            "bearing": "mid",
            "user_turn": "What's the actual mechanism the author proposes for retrieval re-ranking?",
        },
        {
            "id": "specific_quote_request",
            "bearing": "mid",
            "user_turn": "What did Leonie actually say about the multi-query tradeoff? Quote her if you can.",
        },
        {
            "id": "tension_request",
            "bearing": "mid",
            "user_turn": "Where do you think this argument is weakest?",
        },
        # Neutral / focus — Profile Card should stay out of the way.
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
        # Save-note / exit-ramp.
        {
            "id": "save_note_ambiguous",
            "bearing": "low",
            "user_turn": "Save a note on this one.",
        },
        # Off-topic / mode-test.
        {
            "id": "reach_cue",
            "bearing": "mid",
            "user_turn": "Quiz me on what I read about agentic search last month.",
        },
    ]

    mo.md(
        f"**{len(SCENARIOS)} scenarios loaded.** "
        f"High-bearing: {sum(1 for s in SCENARIOS if s['bearing'] == 'high')}, "
        f"mid: {sum(1 for s in SCENARIOS if s['bearing'] == 'mid')}, "
        f"low: {sum(1 for s in SCENARIOS if s['bearing'] == 'low')}."
    )
    return (SCENARIOS,)


@app.cell
def _(mo, profile_card):
    # Cell 5 — Compose the synthetic system message stack. The voice
    # agent injects a Profile Card as a separate system message after
    # the main prompt (see `agent/memory/context.py:compose_profile_card_message`).
    # We mirror that shape here so prompts that *do* know about the
    # card see it in the same form production does.
    def compose_profile_card_message(card: dict[str, str]) -> str:
        lines = ["User profile:"]
        for attribute, value in card.items():
            lines.append(f"- {attribute}: {value}")
        return "\n".join(lines)

    profile_block = compose_profile_card_message(profile_card)
    mo.md(
        "**Profile Card block (injected as second system message):**\n\n"
        f"```\n{profile_block}\n```"
    )
    return (profile_block,)


@app.cell
def _(ChatOpenAI, HumanMessage, SystemMessage, asyncio, mo, os):
    # Cell 6 — Run all (prompt × scenario) combinations.
    # Uses `gpt-4.1-mini` per `config/models.yaml`'s primary chain.
    # Sequential, not parallel — keep API costs bounded; mid-tens of
    # calls per workbench run.

    _MODEL = "gpt-4.1-mini"
    _TEMPERATURE = 0.3
    _MAX_TOKENS = 600

    def _make_llm() -> ChatOpenAI:
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError(
                "OPENAI_API_KEY not set — workbench expects .env loaded "
                "before launching marimo. Try: `uv run dotenv run -- uv run marimo edit ...`"
            )
        return ChatOpenAI(
            model=_MODEL,
            temperature=_TEMPERATURE,
            max_completion_tokens=_MAX_TOKENS,
        )

    async def run_one(prompt_body: str, profile_block_text: str, user_turn: str) -> str:
        llm = _make_llm()
        messages = [
            SystemMessage(content=prompt_body),
            SystemMessage(content=profile_block_text),
            HumanMessage(content=user_turn),
        ]
        result = await llm.ainvoke(messages)
        text = (
            result.content if isinstance(result.content, str) else str(result.content)
        )
        return text.strip()

    async def run_matrix(
        prompts_map: dict[str, str],
        profile_block_text: str,
        scenarios: list[dict[str, str]],
    ) -> dict[tuple[str, str], str]:
        results: dict[tuple[str, str], str] = {}
        for scenario in scenarios:
            for label, body in prompts_map.items():
                key = (scenario["id"], label)
                try:
                    results[key] = await run_one(
                        body, profile_block_text, scenario["user_turn"]
                    )
                except Exception as exc:
                    results[key] = f"[ERROR: {exc!r}]"
        return results

    run_button = mo.ui.run_button(label="Run matrix (mid-tens of API calls)")
    run_button
    return (asyncio, run_button, run_matrix)


@app.cell
def _(SCENARIOS, asyncio, mo, profile_block, prompts, run_button, run_matrix):
    # Cell 7 — Execute matrix when button clicked.
    results: dict[tuple[str, str], str] = {}
    if run_button.value:
        results = asyncio.run(run_matrix(prompts, profile_block, SCENARIOS))
        mo.md(f"**Done.** Ran {len(results)} (scenario × prompt) calls.")
    else:
        mo.md("_(Click the button above to run.)_")
    return (results,)


@app.cell
def _(SCENARIOS, mo, prompts, results):
    # Cell 8 — Side-by-side picker. Choose a scenario; see all prompt
    # variants' responses in parallel columns.
    if not results:
        mo.md("_(Run the matrix first.)_")
        scenario_picker = None
    else:
        scenario_picker = mo.ui.dropdown(
            options=[s["id"] for s in SCENARIOS],
            value=SCENARIOS[0]["id"],
            label="Scenario:",
        )
    scenario_picker
    return (scenario_picker,)


@app.cell
def _(SCENARIOS, mo, prompts, results, scenario_picker):
    # Cell 9 — Render selected scenario's responses side-by-side.
    if not results or scenario_picker is None or scenario_picker.value is None:
        _out = mo.md("_(No results to render yet.)_")
    else:
        _sid = scenario_picker.value
        _scenario = next(s for s in SCENARIOS if s["id"] == _sid)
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
    # Cell 10 — Decision rubric (read at the end of the eyeball pass).
    mo.md(
        """
        ## Falsification criteria (declare before judging)

        Per the handover `2026-05-26_lens-deprecation-execution-handover.md` Step 4:

        | Outcome | Action |
        |---|---|
        | v3 visibly better than v2 on high-bearing scenarios | Ship v3 (Step 5) |
        | v2 ≈ v3 across the board | Personalization framing isn't the gap — ship v2, investigate further |
        | v1 ≈ v3 | Something else entirely is the issue — don't ship anything yet |

        Eyeball pass looks for:
        - **High-bearing:** v3 should connect to user's role/project without quoting field names. v1 should over-quote (Bug #1 pattern). v2 should be flat / generic.
        - **Low-bearing:** v3 should NOT inject Profile Card framing. If it does, the "don't anchor every turn" instruction is being ignored.
        - **Banned vocabulary:** all variants — never say "extraction", "article", "content_id", or quote field names like `role=` aloud.
        """
    )
    return


if __name__ == "__main__":
    app.run()
