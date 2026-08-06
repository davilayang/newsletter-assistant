# `verification/` — Grounding the agent's output

> Synced to branch `docs/verification-maturity-axes` · 2026-08-06. Verification
> code state: post-session `claude-sonnet-5` judge over `ask_about_content`
> (PR #471). Update this line when the shipped surface or judge changes.

Hub for the working documents on **agent-response verification** — keeping what
the voice agent *says* grounded in the content it was given. The initial
implementation covers one surface (the `ask_about_content` drill-down tool); the
goal is every voice-agent response verified and monitored.

## Directory tree

```bash
docs/verification/
  ├── README.md          # This file — orientation, charter, scope, code map
  ├── maturity-axes.md   # The 7-axis map of how far verification still has to travel
  ├── approaches.md      # Every way to verify — current / retired / considered, with the why
  ├── decisions.md       # ADR-style locked / pending / reversed decisions (from the Notion Decisions DB)
  ├── evaluations.md     # The evals that judged each approach + their results
  └── open-problems.md   # Bug→idea bridge — verification-relevant bugs + candidate directions
```

## Program charter

- **End goal:** verify every spoken agent surface — the fetch summary, the
  drill-down answer, recall, articulation prompts, free main-agent turns — not
  one tool.
- **Current beachhead:** the `ask_about_content` drill-down tool only.
- **Trusted basis today:** raw-source faithfulness (the fetched article text).
  *Not* KP's pre-extracted claim store — that was tested (`evaluations.md` E7)
  and over-refuses when KP's extraction dropped a supporting claim.

```
SPOKEN SURFACE             REFERENCE (truth)       STRUCTURAL    SEMANTIC JUDGE       STATUS
                                                   (live, code)  (post-session)
──────────────────────────────────────────────────────────────────────────────────────────────
ask_about_content          fetched source          ✓ shipped     ✓ calibrated         VERIFIED
  (drill-down)             (raw article text)                     κ0.716 / leak0.94
initial fetch summary      fetched source          ✗             ✗                    UNVERIFIED ◄ next
recall answers             different substrate      ✗             ✗                    UNVERIFIED
  (wiki / notes / briefs)  (not the article)
articulation prompts       user's own words         ✗             ✗                    UNVERIFIED
  + tie-backs              (+ source)
free main-agent turns      none / mixed             ✗             ✗                    UNVERIFIED
──────────────────────────────────────────────────────────────────────────────────────────────
One surface lit. The seven axes in maturity-axes.md describe how the rest get lit.
```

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
- **Free voice-agent turns** — anything the main agent says outside a tool. A live
  instance is already logged: the agent confabulates "the source doesn't mention
  X" from the Topic Card without checking (`open-problems.md`).

Extending verification to these is future work, tracked in `decisions.md` and
seeded in `open-problems.md`.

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
