# `verification/` — grounding the agent's spoken output

**Status:** living design doc. Settled parts are marked as such; open parts are
marked **OPEN** with the decision still to make.

## What "verification" means here

`newsletter-assistant` is a voice agent that fetches an article/podcast/video,
summarises it, and answers the user's follow-up questions out loud. **Verification
is the guarantee that what the agent *says* is grounded in the fetched source (or
other citable data) — not invented, not overstated, not misattributed.** In a
voice product this matters more than in a chat product: the user can't see a
citation footnote, can't skim the source, and tends to trust a confident spoken
answer. An ungrounded sentence spoken aloud is a silent trust leak.

This subsystem is scoped to the **`ask_about_content` drill-down tool** — the one
path where the agent goes back to the *full* source text to answer a specific
question (quotes, numbers, named examples, tradeoffs). The shallow summary path
is a ~10x compression produced once at fetch time; `ask_about_content` is where
the agent makes fresh, specific factual claims at answer time, so it is where
grounding can fail and where verification has to live.

## The substrate — how the tool produces something checkable

The design choice that makes verification *possible* is that the tool does not
return free prose. It returns a **structured triple** built so that every spoken
point is tied to a source location by construction.

The flow (settled):

1. **Load the full source** (`content_md`) for the requested `content_id` from the
   local corpus. Missing → return a "not found" string, no model call.
2. **Chop the source into citable units** — sentence-split the body; any sentence
   over 500 characters is re-chunked into ~320-char word windows (caption-sourced
   transcripts can be nearly punctuation-free, which would otherwise yield one
   giant unit that can't localise a citation). Result: an ordered list of small
   source spans.
3. **Number the units** — `[0] first span`, `[1] second span`, … . These indices
   are the only legal citation handles. The exact same numbering function is
   shared by the production tool and the offline eval runners, so offline scoring
   sees identical indices to production — no drift.
4. **One structured LLM call.** The numbered source is the (cacheable) content
   message; the instruction is the versioned answer prompt plus the user's
   question. The model must return a fixed schema:

   ```
   ContentAnswer:
     claims: list of { text, cited_indices: [int] }   ← generated FIRST
     rendered_answer: str                              ← generated SECOND
   ```

5. **Speak only `rendered_answer`.** The claims are traced, never spoken.

**Why the field order is load-bearing (settled, and the core faithfulness
mechanism).** Under strict schema decoding the model emits fields in declaration
order. Declaring `claims` first forces the model to **commit its source-pointed
claims before it writes the spoken reply** — the reply is then a *projection* of
already-cited claims, not a free paragraph that citations get bolted onto
afterward. This is "grounding by construction." The prompt reinforces it: the
spoken reply must be built only from the claims, must carry no `[i]` markers (a
voice would read the numbers aloud), and must say "I don't see that in the
content" with empty `claims` when the source is silent.

This shape was chosen on evidence: a 73-question production gold (jury-labelled,
leak-averse) showed the older free-narrative shape bled `[i]` markers into speech
on ~40% of answers and, being ungoverned by the claims, could not be policed by
any verifier. A single constrained call also beat a 3-call "recall-max" pipeline
at every model tier — that pipeline fabricated 5–7x more by manufacturing a "yes"
on questions the source answers with "no".

## Failure-mode taxonomy

Every way `ask_about_content` can fail, and how each is detectable:

| # | Failure | Detect by |
|---|---|---|
| F1 | Content not found / empty body | **code** |
| F2 | Degenerate chunking (giant or over-split units → citations can't localise) | **code** (unit-length stats) |
| F3 | Uncited claim (no `cited_indices`) | **code** |
| F4 | Dangling citation (index outside `[0, n_units)`) | **code** |
| F5 | Miscited (index in range, but the cited line doesn't support the claim) | **judge** |
| F6 | Fabrication (asserts what no source line supports) | **judge** |
| F7 | Overstatement (source hedges "may/preliminary"; claim states it as fact) | **judge** |
| F8 | Marker leak (`rendered_answer` contains `[i]` markers, read aloud) | **code** (regex) |
| F9 | Speaks beyond claims (prose asserts what no claim covers) | judge |
| F10 | Off-question (true, cited, but answers a different question) | **judge** |
| F11 | False refuse (source has the answer; model wrongly says "I don't see that") | **judge** |
| F12 | Answers when it should refuse (source silent, model answers anyway) | **judge** |
| F13 | Padding / over-length for the question type | code (length) + judge (relevance) |
| F14 | Low coverage (drew on too little of the source) | code |
| F15 | Redundant repeated calls (same question re-asked) | code |
| F16 | Sub-agent exception | **code** (already covered by retrieval-success scoring) |
| F17 | Slow sub-agent call | code (already covered by latency scoring) |

**The load-bearing split:** the *code-detectable* failures (F1–F4, F8, F14) are
cheap but shallow — they check that a citation is **present and in range**, never
that it is **true**. Every failure that actually misleads the user (F5–F12 — a
citation pointing at the wrong line, a manufactured "yes", a stripped hedge) is
**semantic** and needs an LLM judge. Code can prove a pointer exists; only a judge
can prove the pointer is honest.

## Scoring design

Rule applied throughout: **combine failures a dashboard consumer reacts to
identically and that share a detection method; split when a dip routes to a
different fix; put judge-needed signals offline, not on a live per-session tile
(cost + reliability).**

### Live (deterministic, per session, observe-only) — settled

The tool never blocks or hedges in production; these post to the observability
dashboard as watch signals, they do not gate the answer.

- **`answer_groundedness`** — one claim-weighted rate of *structurally broken*
  claims (F3 uncited **or** F4 dangling). A dip means the grounding structure
  regressed → check the prompt/schema. The raw uncited/dangling counts are kept
  as trace attributes on the same span so a fixer can see which half moved.
  Replaces the earlier separate `answer_uncited_rate` + `answer_dangling_rate`
  tiles.
- **`answer_marker_leak`** — binary tripwire: `1.0` unless any `rendered_answer`
  contained an `[i]` marker (F8). Cheap regex, and a *known live regression* even
  on the current prompt, so it earns a standalone gate. Deliberately **not** folded
  into groundedness — it's a different bug (speech contamination), with a different
  fix (the projection prompt), and a must-never contract should alarm loudly rather
  than be diluted into a rate.

Demoted off the live set: `answer_coverage` (F14 — a recall proxy, length-confounded
→ moves to the offline recall score below) and `answer_claim_count` (informational
→ trace attribute only).

### Offline (LLM-judge, gold-scored) — where the real signal lives — **OPEN**

The semantic failures (F5–F12) collapse into **two questions**, not seven tiles:

- **`answer_precision`** — of what the answer asserted, how much the cited source
  actually supports (F5/F6/F7/F9/F12).
- **`answer_recall`** — of what the source could answer, how much was wrongly
  refused or left uncovered (F10/F11 + F14).

These are offline because a per-session LLM judge on the live path is too costly
and not yet reliable enough to trust unattended.

**OPEN — the method is not yet decided.** Before a judge is trusted to score
precision at scale it has to be calibrated against human labels, and the
verifier's *architecture* (how it aligns a claim to its cited units, what verdict
scale it uses) is still under evaluation. The relevant harnesses live in the eval
package (`packages/eval/src/eval/grader_validation/` — the grader-vs-human
calibration category, holding the grounding-verifier baseline and the claim-level
faithfulness gold). This doc will record the chosen method once that evaluation
lands; see [`open-questions.md`](open-questions.md) for the specific decisions
still in flight.

## Where the code lives

- **Tool + substrate:** `services/agent/src/agent/tools/content.py`
  (`ask_about_content`), `services/agent/src/agent/tools/grounding.py`
  (`build_citable_units`, the `ContentAnswer` schema, `answer_stats`).
- **Shared source-numbering:** `packages/core/src/core/grounding_format.py`
  (`format_numbered_source`) — the single writer used by both production and the
  offline eval runners.
- **Answer prompt:** `packages/core/src/core/prompts/ask_about_content/`
  (the `"current"` label resolves to the configured version).
- **Live scores:** computed in `services/agent/src/agent/evaluators/run.py`,
  declared in `packages/eval/src/eval/session_scores/registry.py`.
- **Offline gold + verifier calibration:**
  `packages/eval/src/eval/grader_validation/`.
