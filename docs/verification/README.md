# `verification/` — Grounding the agent's output

Hub for working documents on agent-response verification — i.e. keeping what the
agent says grounded on a given content.

## Map

| Doc | What it holds | Read it for |
|---|---|---|
| `README.md` (this file) | Problem statement, scope, where the code lives | The 5-minute orientation |
| [`approaches.md`](approaches.md) | The failure-mode taxonomy + every way to verify — current, tried-and-retired, considered-not-built, with the why-not | "What have we actually tried, and why did the alternatives lose?" |
| [`decisions.md`](decisions.md) | The locked / pending / reversed decisions, aggregated from the Notion Decisions DB | "What's settled and who decided it?" |
| [`evaluations.md`](evaluations.md) | The evals that judged each implemented approach + their results | "What's the evidence?" |
| [`maturity-axes.md`](maturity-axes.md) | The map of the space verification travels through — 7 grounding-track axes, where we are on each, and why the next move is deferred | "How far does this still have to go, and what's next?" |

Reading order for a cold reader: this file → `approaches.md` (what we do and why
the alternatives lost) → `decisions.md` (the locked calls) → `evaluations.md`
(the evidence) → `maturity-axes.md` (the road still ahead).

## Problem statement

In a voice session the agent responds to the user either by narrating from a given
content (an article, podcast, or video transcript) or by answering follow-up
questions. LLMs hallucinate by nature, so those responses may or may not be true —
and a false one spoken aloud is a serious problem for the Knowledge OS framing,
whose whole premise is that what you consume is faithfully retained.

**Verification is the guarantee that what the agent *says* is grounded in the
fetched source (or other citable data)** — not invented, not overstated, not
misattributed. Voice makes it acute: the user can't see a citation footnote,
can't skim the source, and tends to trust a confident spoken answer. An ungrounded
sentence spoken aloud is a silent trust leak — the failure this subsystem exists
to prevent.

## Scope — what is and isn't verified today

### In scope — the `ask_about_content` drill-down tool

This is the one path with a checkable substrate, and where verification lives. It
fires when the user pushes past the summary for specifics (quotes, numbers, named
examples, tradeoffs) — the moment the agent makes *fresh, specific* factual claims
at answer time, which is where grounding can fail.

1. **User raises a question** the narrative summary can't answer, so the voice
   agent decides to check the raw content.
2. **Agent invokes `ask_about_content`** — passes the `content_id` and the phrased
   question as the tool call.
3. **The tool loads the full source** and chops it into small **citable units**,
   numbered `[0] … [1] …` (the only legal citation handles).
4. **One structured LLM call** returns a `ContentAnswer` — a list of `claims`
   (each with the source indices it cites) generated **before** the spoken reply,
   so the reply is a projection of already-cited claims ("grounding by
   construction"), plus the `rendered_answer` prose.
5. **The tool speaks only `rendered_answer`.** The claims (and their citation
   indices) are traced for verification, never spoken.

This structure — claims committed to source indices before the answer — is what
makes the response checkable at all. See `approaches.md` for the mechanism and
`evaluations.md` for why this shape was chosen over the alternatives.

**How the check runs:** deterministic structural checks run live and observe-only
(uncited / dangling / marker-leak — cheap, always-on). The semantic check — is the
claim actually *true* against the source — is an LLM judge (`claude-sonnet-5`,
cross-family to the agent's own model) that runs **after** each session and posts
an over-time trust metric to Langfuse. It does **not** gate or hedge the spoken
answer (an in-hot-path gate was built, then paused for no useful live signal). The
judge was calibrated against a 100-claim human gold before being trusted — it
catches 15/16 fabrications with zero waved through as fact (`evaluations.md` E10).

### Other surfaces — spoken, but not verified today (the honest boundary)

These paths also speak to the user and are currently **unguarded**:

- **The initial fetch's narrative summary** — the most-heard surface, and the top
  candidate for extending verification next (tracked as a pending decision).
- **Recall from memory** — wiki / notes / briefs, which would ground against a
  *different* citable substrate, not the article text.
- **Free voice-agent turns** — anything the main agent says outside a tool.

Extending verification to these is future work, tracked in `decisions.md`.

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
