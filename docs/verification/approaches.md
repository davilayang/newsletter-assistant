# Approaches to verifying the agent's response

What can go wrong, what we do about it today, what we considered and rejected,
and what's still in progress. Scope is the `ask_about_content` drill-down tool
(see [`README.md`](README.md)).

## The failure-mode taxonomy (what every approach is measured against)

Every way `ask_about_content` can fail, and how each is detectable:

| # | Failure | Detect by |
|---|---|---|
| F1 | Content not found / empty body | **code** |
| F2 | Degenerate chunking (giant or over-split units → citations can't localise) | **code** (unit-length stats) |
| F3 | Uncited claim (no `cited_indices`) | **code** |
| F4 | Dangling citation (index outside `[0, n_units)`) | **code** |
| F5 | Miscited (index in range, but the cited line doesn't support the claim) | **judge** |
| F6 | Fabrication (asserts what no source line supports) | **judge** |
| F7 | Overstatement (source hedges "may / preliminary"; claim states it as fact) | **judge** |
| F8 | Marker leak (`rendered_answer` contains `[i]` markers, read aloud by TTS) | **code** (regex) |
| F9 | Speaks beyond claims (prose asserts what no claim covers) | judge |
| F10 | Off-question (true, cited, but answers a different question) | **judge** |
| F11 | False refuse (source has the answer; model wrongly says "I don't see that") | **judge** |
| F12 | Answers when it should refuse (source silent, model answers anyway) | **judge** |
| F13 | Padding / over-length for the question type | code (length) + judge (relevance) |
| F14 | Low coverage (drew on too little of the source) | code |
| F15 | Redundant repeated calls (same question re-asked) | code |
| F16 | Sub-agent exception | **code** (covered by retrieval-success scoring) |
| F17 | Slow sub-agent call | code (covered by latency scoring) |

**The load-bearing split.** The *code-detectable* failures (F1–F4, F8, F14) are
cheap but shallow — they check that a citation is **present and in range**, never
that it is **true**. Every failure that actually misleads the user (F5–F12 — a
citation pointing at the wrong line, a manufactured "yes", a stripped hedge) is
**semantic** and needs an LLM judge. Code can prove a pointer exists; only a
judge can prove the pointer is honest. This split is why verification runs on two
tracks: a cheap deterministic one live, and a semantic one offline.

## Approach 1 (current, shipped) — make the answer checkable by construction

The design choice that makes verification *possible* is that the tool does not
return free prose. It returns a **structured triple** built so that every spoken
point is tied to a source location.

The flow:

1. **Load the full source** (`content_md`) for the `content_id`. Missing → return
   a "not found" string, no model call.
2. **Chop into citable units** — sentence-split the body; any sentence over 500
   characters is re-chunked into ~320-char word windows (caption-sourced
   transcripts can be nearly punctuation-free, which would otherwise yield one
   giant, un-localisable unit).
3. **Number the units** — `[0] first span`, `[1] second span`, … . These indices
   are the only legal citation handles, and the numbering function is shared with
   the offline eval runners (no prod-vs-eval drift).
4. **One structured LLM call.** The numbered source is the (cacheable) content
   message; the instruction is the versioned answer prompt plus the question. The
   model must return:

   ```
   ContentAnswer:
     claims: list of { text, cited_indices: [int] }   ← generated FIRST
     rendered_answer: str                              ← generated SECOND
   ```

5. **Speak only `rendered_answer`.** The claims are traced, never spoken.

**Why field order is load-bearing (the core mechanism).** Under strict schema
decoding the model emits fields in declaration order. Declaring `claims` first
forces it to **commit source-pointed claims before writing the spoken reply** —
the reply is then a *projection* of already-cited claims, not a free paragraph
that citations get bolted onto afterward. This is "grounding by construction."
The prompt reinforces it: the spoken reply is built only from the claims, carries
no `[i]` markers, and must say "I don't see that in the content" with empty
`claims` when the source is silent.

## Approach 2 (current, shipped) — cheap deterministic checks, live + observe-only

Over the structured triple, code computes per-session structural signals and
posts them to the observability dashboard. The tool **never blocks or hedges** in
production — these observe, they do not gate. They catch F3 / F4 / F8 / F14 (the
structural, not semantic, failures). The current live-score design (combine
uncited + dangling into one groundedness watch, keep marker-leak as its own
tripwire, demote coverage/claim-count) is detailed in `evaluations.md` and the
tracked `SCORE_LEDGER.md`.

## Approach 3 (in progress) — semantic verification by LLM judge, offline

The semantic failures (F5–F12) collapse into **two questions**, not seven tiles:
**precision** (of what the answer asserted, how much the cited source actually
supports) and **recall** (of what the source could answer, how much was wrongly
refused or left uncovered). These run **offline**, not on the live path, because
a per-session LLM judge is too costly and not yet calibrated enough to trust
unattended.

**Still being decided** (the working edge):

- **Alignment** — does the judge compare a claim against *only its cited units*
  (tight, but blind to a claim that's true elsewhere and merely mis-cited) or
  against the *whole source* (catches that, costlier + looser)?
- **Verdict scale** — binary (grounded / not) vs a ternary separating a
  legitimate hedge from an outright reject (ground / hedge / reject), which
  matches how faithfulness actually degrades.
- **Calibration** — the judge has to agree with human labels before it scores at
  scale; that agreement pass gates trusting it.
- **Derived claims** — a useful answer often *synthesises* two source facts into
  a conclusion the source never states verbatim. That's legitimate, not
  fabrication, but can't be checked by matching one cited unit. The guard is
  against the **plausible leap**: a synthesis that sounds reasonable but the
  source doesn't license.

These are pending decisions, tracked in `decisions.md`; the harnesses live in
`packages/eval/src/eval/grader_validation/`.

## Considered and rejected (why-not)

- **Free-narrative answer + post-hoc verify.** The pre-`v2` shape let the model
  write an unbounded paragraph decoupled from the claims. Rejected: on a
  73-question production gold it bled `[i]` markers into speech on ~40% of answers
  and, being ungoverned by the claims, could not be policed by any verifier at all
  (there was nothing structured to check the prose against).
- **3-call "recall-max" pipeline.** A multi-call design aimed at maximum source
  coverage. Rejected: it fabricated 5–7x more than the single constrained call by
  manufacturing a "yes" on questions the source answers with "no" — recall bought
  at the cost of precision, the wrong trade for a trust surface.
- **Lexical grounding gate** (the old `verify_*` scores). A substring/keyword
  check that a claim's words appear in the source. Dropped: shallow (paraphrase
  evades it) and it created dead dashboard tiles; superseded by the
  structural-stats + offline-judge split.
- **In-hot-path live grounding gate** (tool refuses/hedges when a claim looks
  ungrounded, before speaking). Deferred: it adds latency on the voice critical
  path and, run on an un-calibrated judge, its false positives are a *refused-but-
  correct* answer spoken as "I don't see that" — a worse user outcome than the
  observed miss. Revisit only after the offline judge is calibrated (see
  `decisions.md`).
