# `verification/` — grounding the agent's spoken output

> **Status:** living design doc set. Each file is dated where a claim is
> time-sensitive; decisions carry their own status (Active / Pending / Reversed).

## Map

```
README.md       # problem statement + how the docs fit together (this file)
approaches.md   # ways to verify the agent's response — current, considered, why-not
decisions.md    # consolidated locked/pending decisions, aggregated from the Notion Decisions DB
evaluations.md  # the evals that validated the implemented approaches + their results
```

Reading order for a cold reader: this file → `approaches.md` (what we do and why
the alternatives lost) → `decisions.md` (the locked calls behind it) →
`evaluations.md` (the evidence).

## The problem

`newsletter-assistant` is a voice agent that fetches an article / podcast /
video, summarises it, and answers the user's follow-up questions **out loud**.
**Verification is the guarantee that what the agent *says* is grounded in the
fetched source (or other citable data) — not invented, not overstated, not
misattributed.**

Voice makes this acute. The user can't see a citation footnote, can't skim the
source, and tends to trust a confident spoken answer. An ungrounded sentence
spoken aloud is a silent trust leak — the failure this whole subsystem exists to
prevent.

## Scope — what is and isn't verified today

**In scope (where verification lives):** the **`ask_about_content` drill-down
tool** — the one path where the agent goes back to the *full* source text to
answer a specific question (quotes, numbers, named examples, tradeoffs). The
shallow summary path is a ~10x compression produced once at fetch time;
`ask_about_content` is where the agent makes fresh, specific factual claims at
answer time, so it is where grounding can fail and where the checkable substrate
had to be built.

**Not yet verified (the honest boundary):** the other paths where the agent
speaks — the fetch summary narrative, the recall lanes (wiki / notes / briefs,
which ground against a *different* citable substrate, not the article text), and
free main-agent turns. These are unguarded today. Extending verification to them
is future work, tracked as a pending decision in `decisions.md`.

## Where the code lives

- **Tool + substrate:** `services/agent/src/agent/tools/content.py`
  (`ask_about_content`), `services/agent/src/agent/tools/grounding.py`
  (`build_citable_units`, the `ContentAnswer` schema, `answer_stats`).
- **Shared source-numbering:** `packages/core/src/core/grounding_format.py`
  (`format_numbered_source`) — the single writer used by both production and the
  offline eval runners, so offline scoring sees identical citation indices to
  production.
- **Answer prompt:** `packages/core/src/core/prompts/ask_about_content/`
  (the `"current"` label resolves to the configured version).
- **Live scores:** computed in `services/agent/src/agent/evaluators/run.py`,
  declared in `packages/eval/src/eval/session_scores/registry.py`, cataloged in
  `packages/eval/src/eval/session_scores/SCORE_LEDGER.md`.
- **Offline gold + verifier calibration:**
  `packages/eval/src/eval/grader_validation/`.
