# `verification/` — Grounding the agent's output

Hub for the working documents on **agent-response verification** — keeping what
the voice agent *says* grounded in the content it was given: not invented, not
overstated, not misattributed. 

LLMs hallucinate by nature, so a false sentence spoken aloud breaks the Knowledge 
OS premise that what you consume is faithfully retained. Voice makes it acute — 
the user can't see a citation footnote, can't skim the source, and trusts a 
confident spoken answer, so an ungrounded sentence is a silent trust leak. 
That is the failure this subsystem exists to prevent.

## Program Charter

- **End Goal:** verify every spoken agent surface
  - Coaching probes
  - Drill-down answer (WIP)
  - Extraction narrative
  - Free agent turns
  - Memory recall
- **Trusted Basis**: raw-source faithfulness (the fetched article text).
  - Note that the content in the source may be falsy, so 'grounded' not necessary equals 'truth'

| Spoken surface | Reference (truth) | Structural check (live, code) | Semantic judge (post-session) | Status |
|---|---|---|---|---|
| Coaching probes (+ tie-backs) | user's own words (+ source) | ✗ | ✗ | UNVERIFIED |
| Drill-down answer (`ask_about_content`) | fetched source (raw article text) | ✓ shipped | ✓ calibrated (κ 0.716 / leak 0.94) | **VERIFIED** |
| Extraction narrative | fetched source | ✗ | ✗ | UNVERIFIED ◄ next |
| Free agent turns | none / mixed | ✗ | ✗ | UNVERIFIED |
| Memory recall (wiki / notes / briefs) | different substrate (not the article) | ✗ | ✗ | UNVERIFIED |

One surface lit. Extending to the unverified surfaces is future work — bounded by
`constraints.md`, seeded in `open-problems.md`, settled in `decisions.md`.

## The doc set

Ordered as a cold reader should read them:

1. **`README.md`** (this file) — charter, scope, where the code lives. The
   5-minute orientation.
2. **[`approaches.md`](approaches.md)** — the failure-mode taxonomy + every way
   to verify (current, tried-and-retired, considered-not-built, with the why-not).
   *What we do, and why the alternatives lost.*
3. **[`decisions.md`](decisions.md)** — the locked / pending / reversed
   decisions, from the Notion Decisions DB. *What's settled and who decided it.*
4. **[`evaluations.md`](evaluations.md)** — the evals that judged each
   implemented approach + their results. *The evidence.*
5. **[`constraints.md`](constraints.md)** — the hard rules any verification idea
   must clear, each earned from a real failure. *The test-bench for a new idea.*
6. **[`open-problems.md`](open-problems.md)** — bug→idea bridge:
   verification-relevant bugs (from the Notion Bugs DB) + candidate directions.
   *What's broken now, and what we could try.*


## Surface Overview

One subsection per spoken surface (charter-table order). Only the drill-down
answer is verified today; each other surface states what it is, why it's
unverified, and the candidate direction.

### Coaching probes — UNVERIFIED

The agent probes the user to restate or apply the content, and ties it back to
the user's own work. Truth anchor is unusual: the *user's own words* (plus the
source). The grounding risk is the **tie-back** — the agent inventing a bridge to
the user's project that isn't real. No check today. Direction: a
provenance-class check (is the tie-back grounded or invented?); see
`open-problems.md`.

### Drill-down answer — VERIFIED

`ask_about_content` is the one path with a checkable substrate. It fires when the
user pushes past the extraction narrative for specifics (quotes, numbers, named examples,
tradeoffs) — the moment the agent makes *fresh, specific* factual statements at answer
time, which is where grounding can fail.

1. **User raises a question** the extraction narrative can't answer, so the agent
   decides to check the raw content.
2. **Agent invokes `ask_about_content`** with the `content_id` and the question.
3. **The tool loads the full source** and chops it into small **citable units**,
   numbered `[0] … [1] …` (the only legal citation handles).
4. **One structured LLM call** returns a `ContentAnswer` — a list of `statements`
   (each citing source indices) generated **before** the spoken reply, so the
   reply is a projection of already-cited statements ("grounding by construction"),
   plus the `rendered_answer` prose.
5. **The tool returns only `rendered_answer`**, wrapped in `<untrusted_content>` tags (`wrap_untrusted`), and that is all that is spoken. The statements and their citation
   indices are traced for verification, never spoken.

Statements committed to source indices *before* the answer is what makes the response
checkable at all. See `approaches.md` for the mechanism, `evaluations.md` for why
this shape beat the alternatives.

**How the check runs:** deterministic structural checks run live and observe-only
(uncited / dangling / marker-leak — cheap, always-on). The semantic check — is the
statement actually *true* against the source — is an LLM judge (`claude-sonnet-5`,
cross-family to the agent's own model) that runs **after** each session and posts
an over-time trust metric to Langfuse. It does **not** gate or hedge the spoken
answer (an in-hot-path gate was built, then paused for no useful live signal). The
judge was calibrated against a 100-statement human gold — it catches 15/16
fabrications with zero waved through as fact (`evaluations.md` E10).

That judge checks only `statements → source` — whether the statements are true. It never
reads the spoken `rendered_answer`, so a second, separate post-session check
(`spoken_faithful`, shipped 2026-08-10) asks whether what the user actually
*heard* still matches those statements: the main agent rephrases the tool result
before TTS, and that rephrasing can add unsupported material or overstate a
covered statement. `spoken_faithful` ships **observe-only, uncalibrated** — no
human gold has judged it yet, so read it as a trend signal, not a trust
number. See `packages/eval/src/eval/session_scores/spoken_faithfulness.py`.

**Where the code lives:**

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

### Extraction narrative — UNVERIFIED (next)

The lossy whole-content condensation spoken right after a fetch — the
most-heard surface (it plays on nearly every fetch — content under 2,000
characters and a failed narrative call fall back to raw source instead;
drill-down is comparatively rare), and the top candidate for extending
verification. Grades against the **same** source-faithfulness
reference as the drill-down, so it forces no new reference type. Today it is
free-prose with no statement-to-source traceability. The cheap path is **not** to
bolt a judge onto it but to make it **grounded-by-construction** like the
drill-down (statements-first, cite-before-speak), so there's less to verify. The
upstream KP extractor already carries this gap (KP's own durable, content-scoped
`claim` object, distinct from NA's ephemeral per-answer `Statement`): ~93% claim-level grounding at
baseline with fact-slot hallucinations from training-data priors, and a written
but un-built "citation-in-schema" mitigation (`open-problems.md`).

### Free agent turns — UNVERIFIED

Anything the main agent says outside a tool. No fixed truth-anchor (none / mixed),
so the hardest surface to verify. One live failure is already logged: the agent
confabulates "the source doesn't mention X" from the Topic Card without checking
(`open-problems.md`).

### Memory recall — UNVERIFIED

Answers pulled from memory — wiki / notes / briefs. Would ground against a
*different* citable substrate than the article (not the fetched source), so
advancing it means picking a new reference to check against — the costliest scope
move. No check today.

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
