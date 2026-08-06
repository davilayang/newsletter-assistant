# `verification/` — Grounding the agent's output

Hub for the working documents on **agent-response verification** — keeping what
the voice agent *says* grounded in the content it was given: not invented, not
overstated, not misattributed. LLMs hallucinate by nature, so a false sentence
spoken aloud breaks the Knowledge OS premise that what you consume is faithfully
retained. Voice makes it acute — the user can't see a citation footnote, can't
skim the source, and trusts a confident spoken answer, so an ungrounded sentence
is a silent trust leak. That is the failure this subsystem exists to prevent.

## Program charter

- **End goal:** verify every spoken agent surface — fetch summary, drill-down
  answer, recall, articulation prompts, free main-agent turns.
- **Current beachhead:** the `ask_about_content` drill-down tool only.
- **Trusted basis today:** raw-source faithfulness (the fetched article text).
  *Not* KP's pre-extracted claim store — that was tested (`evaluations.md` E7)
  and over-refuses when KP's extraction dropped a supporting claim.

| Spoken surface | Reference (truth) | Structural check (live, code) | Semantic judge (post-session) | Status |
|---|---|---|---|---|
| `ask_about_content` (drill-down) | fetched source (raw article text) | ✓ shipped | ✓ calibrated (κ 0.716 / leak 0.94) | **VERIFIED** |
| initial fetch summary | fetched source | ✗ | ✗ | UNVERIFIED ◄ next |
| recall answers (wiki / notes / briefs) | different substrate (not the article) | ✗ | ✗ | UNVERIFIED |
| articulation prompts + tie-backs | user's own words (+ source) | ✗ | ✗ | UNVERIFIED |
| free main-agent turns | none / mixed | ✗ | ✗ | UNVERIFIED |

One surface lit. The seven axes in [`maturity-axes.md`](maturity-axes.md)
describe how the rest get lit. Extending to the unverified surfaces is future
work — tracked in `decisions.md`, seeded in `open-problems.md`.

## The doc set

| Doc | What it holds | Read it for |
|---|---|---|
| `README.md` (this file) | Charter, scope, where the code lives | The 5-minute orientation |
| [`maturity-axes.md`](maturity-axes.md) | The map of the space verification travels — 7 grounding-track axes, where we are on each | "How far does this still have to go, and what's next?" |
| [`approaches.md`](approaches.md) | The failure-mode taxonomy + every way to verify — current, tried-and-retired, considered-not-built, with the why-not | "What have we actually tried, and why did the alternatives lose?" |
| [`decisions.md`](decisions.md) | The locked / pending / reversed decisions, aggregated from the Notion Decisions DB | "What's settled and who decided it?" |
| [`evaluations.md`](evaluations.md) | The evals that judged each implemented approach + their results | "What's the evidence?" |
| [`open-problems.md`](open-problems.md) | Bug→idea bridge — verification-relevant bugs (from the Notion Bugs DB) + candidate directions | "What's broken now, and what could we try?" |

Reading order for a cold reader: this file → `approaches.md` (what we do and why
the alternatives lost) → `decisions.md` (the locked calls) → `evaluations.md`
(the evidence) → `maturity-axes.md` (the road still ahead) → `open-problems.md`
(open bugs + ideas).

## How the verified surface works

`ask_about_content` is the one path with a checkable substrate. It fires when the
user pushes past the summary for specifics (quotes, numbers, named examples,
tradeoffs) — the moment the agent makes *fresh, specific* factual claims at answer
time, which is where grounding can fail.

1. **User raises a question** the narrative summary can't answer, so the agent
   decides to check the raw content.
2. **Agent invokes `ask_about_content`** with the `content_id` and the question.
3. **The tool loads the full source** and chops it into small **citable units**,
   numbered `[0] … [1] …` (the only legal citation handles).
4. **One structured LLM call** returns a `ContentAnswer` — a list of `claims`
   (each citing source indices) generated **before** the spoken reply, so the
   reply is a projection of already-cited claims ("grounding by construction"),
   plus the `rendered_answer` prose.
5. **The tool speaks only `rendered_answer`.** The claims and their citation
   indices are traced for verification, never spoken.

Claims committed to source indices *before* the answer is what makes the response
checkable at all. See `approaches.md` for the mechanism, `evaluations.md` for why
this shape beat the alternatives.

**How the check runs:** deterministic structural checks run live and observe-only
(uncited / dangling / marker-leak — cheap, always-on). The semantic check — is the
claim actually *true* against the source — is an LLM judge (`claude-sonnet-5`,
cross-family to the agent's own model) that runs **after** each session and posts
an over-time trust metric to Langfuse. It does **not** gate or hedge the spoken
answer (an in-hot-path gate was built, then paused for no useful live signal). The
judge was calibrated against a 100-claim human gold — it catches 15/16
fabrications with zero waved through as fact (`evaluations.md` E10).

The unverified surfaces in the charter table are unguarded today. One live failure
is already logged: on a free main-agent turn the agent confabulates "the source
doesn't mention X" from the Topic Card without checking (`open-problems.md`).

## Where the code lives

- **Tool + substrate:**
  - `services/agent/src/agent/tools/content.py` (`ask_about_content`)
  - `packages/core/src/core/grounding.py` (`build_citable_units`, the
    `ContentAnswer` schema, `answer_stats`)
- **Shared source-numbering:**
  - `packages/core/src/core/grounding_format.py` (`format_numbered_source`) — the
    single writer used by both production and the offline eval runners, so offline
    scoring sees identical citation indices to production.
- **Answer prompt:**
  - `packages/core/src/core/prompts/ask_about_content/` (the `"current"` label
    resolves to the configured version).
- **Live scores:**
  - computed in `services/agent/src/agent/evaluators/run.py`, declared in
    `packages/eval/src/eval/session_scores/registry.py`, cataloged in
    `packages/eval/src/eval/session_scores/SCORE_LEDGER.md`.
- **Offline gold + verifier calibration:**
  - `packages/eval/src/eval/grader_validation/`.

## Conventions for this folder

- **Verdict-first.** Every decision / eval / approach opens with a bold one-line
  conclusion; the detail follows for the reader who wants the why.
- **Self-contained.** No references to gitignored `ai-plannings/` etc.; spell out
  failure-mode ids (`F01`…) and arm names on first use.
- **Diagrams are ASCII** (Mermaid on request) — greppable, and they survive in a
  plain-text diff / terminal.
- **Graveyard segregation.** Retired and rejected approaches are kept (story bank
  + ideation seeds) but fenced below a divider, out of the live-status read.
- **Notion is source-of-truth** for decisions (Decisions DB), headline eval
  numbers (Eval Runs DB), and bugs (Bugs DB); these files are curated
  projections — surface-then-confirm before writing back.
