# Maturity axes — how far verification has to travel

What this doc is: the **map of the space** agent-response verification moves
through, so any given piece of work can be located ("we're extending axis 4, not
axis 1") and so the next move is chosen deliberately rather than by momentum.
`approaches.md` holds *what we tried*; `decisions.md` holds *what's locked*; this
holds *which direction is which, and how far each one still has to go*.

Everything shipped today (post-session `claude-sonnet-5` judge over
`ask_about_content` claims + three trust scores; calibrated binary κ 0.716 /
leak-recall 0.94 vs a 100-claim human gold) sits in **one corner** of this space:

```
scope     = ask_about_content only
timing    = offline (post-session daemon)
detection = claim-level LLM judge + deterministic structural check
remediation = none (observe-only)
reference = source-faithfulness (the fetched article)
```

Maturity is not "make the judge better," and it is not one number. It is **how
much _justified_ confidence we can place in a _specific_ spoken surface** — a
calibrated fabrication check on drill-down answers says nothing about confidence
in the summary, in recall, or in free conversation. The seven axes below are the
knobs that buy that confidence: which surface, judged against what truth, acted
on how, with what trust in the judge, over what unit.

These are **dimensions of capability and tradeoff, not a slider board where
"more" is always "better."** Hard-gating a live turn is not more mature than
observe-only if the judge is noisy — it suppresses good answers. Expanding scope
without re-calibrating judge-trust (axis 5) is overreach, not progress. Each move
is a bet that pays off only if the instrument under it is sound.

## The two tracks

Verification here means **faithfulness / grounding** — is what the agent said
true against the substrate it should be true against. That is a distinct eval
program from two neighbours that are deliberately *out of this frame*:

- **Voice-delivery quality** — STT mis-transcription, TTS mispronunciation,
  latency, barge-in handling. Shares no truth-anchor with grounding; a perfectly
  grounded claim can still be garbled in the ear. Separate surface, separate eval.
- **Answer quality** — helpfulness, completeness, and whether the answer actually
  resolves the question asked. A fully-grounded, fully-cited answer can still miss
  the point. Also separate — grounding is necessary, not sufficient, for a good
  answer.

Folding either into the grounding axes overloads them (see the axis-1 note
below). They are named here only so the boundary is explicit.

## The grounding-track axes (7)

Each axis is a maturity ladder; today's position is marked **◀ here**.

```
Axis                      rung 0  ──────────────────────────────►  frontier
──────────────────────────────────────────────────────────────────────────────
1  Scope (which surface)  ask_about_content ◄ · summary · recall · articulation · free-turn
2  Timing                 post-session/offline ◄ · near-real-time · in-turn
3a Detection reach        structural + fabrication ◄ · overstatement · omission · misattribution · contradiction
3b Remediation            observe ◄ · alert · soft-hedge · hard-gate · contamination-control
4  Reference type         source-faithfulness ◄ · conversation · world-knowledge · claim-provenance
5  Judge-trust            one gold / one surface ◄ · per-surface gold · drift-monitor · re-gold
6  Unit of judgment       claim (decomp trusted) ◄ · decomp audited · adversarial-split
──────────────────────────────────────────────────────────────────────────────
◄ = current position. Everything shipped sits at or near rung 0 — one surface,
    offline, observe-only, one reference, one gold. The real depth so far is a
    calibrated judge (axis 5) catching fabrication (axis 3a); no axis has
    travelled far. Maturity = moving these rightward deliberately.
```

### 1. Scope — which agent messages get verified

`ask_about_content` **◀ here** → the initial fetch narrative summary → recall
answers (wiki / notes / briefs) → articulation prompts + tie-backs → free
main-agent turns.

Extending scope is **not "more of the same verifier."** Each message type has a
different truth anchor (or none) — so a new scope forces a choice on axis 4 and a
new calibration on axis 5. Scope must also stay clean of *quality dimension*:
"which message type" (this axis) is not "which quality dimension" (the separate
answer-quality track). Blurring the two is how this axis silently absorbs work it
shouldn't own.

### 2. Timing — when the check runs

offline / post-session **◀ here** → near-real-time (between turns) → in-turn
(before the words are spoken).

Cost-coupled: a Sonnet-class judge cannot run inside a voice turn's latency
budget. The deterministic structural check is the only verifier cheap enough to
run live today — so "go realtime" means "which cheap signal fires in-turn,"
not "run the same judge faster." Realtime timing is *also* useful without in-turn
gating — for routing, tracing, adaptive logging, and next-turn repair — so this
axis is not merely a prerequisite for axis 3b.

### 3a. Detection reach — what the check can *catch*

structural plumbing (cited + in-range + no marker leak) **◀ here, deterministic**
+ claim-level fabrication (`reject`) **◀ here, LLM judge** → overstatement
(`hedge`) as a first-class signal → omission (a caveat the source carried that the
answer dropped) → misattribution → cross-turn contradiction.

This is *can we see the failure*. It is deliberately kept separate from what we do
about it (3b) — collapsing the two is the exact confusion the project already
lived through, where a working detector was thrown out because its *remediation*
(hard-gating the live turn) hurt. Keep the detector's reach and the action policy
on different axes so that lesson stays legible.

### 3b. Remediation policy — what happens once a failure is caught

observe (post a score) **◀ here** → alert (dashboard dip a human reviews) →
soft-remediate (append a caveat / hedge the spoken answer) → hard-gate
(regenerate or refuse before speaking) → **contamination control past the current
turn** (mark the memory item untrustworthy, suppress its downstream reuse, repair
on a later turn).

The last rung matters more here than in a stateless chatbot *once* the OS writes
answers into durable typed-claim memory: a fabrication that is spoken-and-gone is
less damaging than one persisted and later recalled as the user's own knowledge.
Remediation therefore extends *beyond* the turn, not just within it. Hard-gating
(the expensive end) requires realtime timing (axis 2); observe / alert / post-hoc
memory-marking do not.

**But that memory-marking rung is not reachable yet — it has no target.** As of
today `ask_about_content` writes nothing recall-visible: the spoken answer plus a
raw `core_llm_calls` telemetry row (`session_store.append_core_llm_call`) is the
entire durable trace, and the `recall` tool never reads that row (it reads wiki /
briefs / notes / conversation vectors only). So there is no persisted memory item
for a reject verdict to flag. Nor is the verdict itself durable: the post-session
judge labels each claim ground/hedge/reject in memory, then `aggregate_verification`
collapses them to one session-level `answer_fabrication_free` float posted to
Langfuse — the per-claim reject labels, and any id linking one back to its
`core_llm_calls` row, are discarded. Contamination control therefore sits
**downstream of** two unbuilt prerequisites: (i) the typed-claim capture substrate
that turns an answer into a recallable memory item (framing §7's `user`/`source`/
`derived` claims), and (ii) a durable, claim-keyed verdict store. It is not the
free parallel move an earlier draft of this doc claimed (see the sequencing note).

### 4. Reference type — what "grounded" is measured against

source-faithfulness — the fetched article **◀ here** → conversation-faithfulness
(does the answer contradict something said earlier this session) → world-knowledge
correctness (recall / unsourced claims — there is *no source to diff against*,
needs a retrieval-augmented or knowledge judge) → claim-provenance (is the agent
laundering the user's own words as source, or source as its own voice — the typed
`source` / `user` / `derived` classes of the OS framing).

Axis 1 cannot advance without picking a reference here: a recall answer graded
against the fetched article is a category error. Conversation-faithfulness is the
cheapest next reference — the transcript is already in hand, no new retrieval.

### 5. Judge-trust per surface — the eval-of-the-eval

one gold, one message type, N=100, calibrated once **◀ here** → per-surface gold +
calibration → drift monitoring as prompts/models change → periodic re-gold.

κ 0.716 / leak-recall 0.94 certifies the judge **on drill-down claims only**. A
judge trusted there is *not* automatically trusted on recall answers or summaries.
Every move along axis 1 owes a fresh gold + re-calibration here — this axis is the
tax on scope expansion, and the reason scope is not free.

### 6. Unit of judgment — the decomposition is part of the instrument

whole answer → **claim-level, decomposition trusted as given ◀ here** →
decomposition-error audited → adversarial-split / omission audited.

Today the checker trusts the sub-agent's own split of its answer into claims
(`ContentAnswer.claims`). But that split *is* part of the measurement instrument,
not a neutral input: a false statement smeared across two individually-hedgeable
fragments, or a risky claim the decomposer simply never emitted, defeats a
perfectly calibrated claim-level judge — and the current frame would register
nothing wrong. This is a sibling to axis 5 (trust in the instrument), distinct
from axis 1 (which *messages*): even within the one shipped surface, the
decomposition step has its own unaudited error.

## Couplings

- **1 ↔ 4 ↔ 5.** A new scope forces a new reference, which forces a new gold +
  calibration. Scope expansion is never a solo move.
- **3b(hard-gate) → 2.** Only the *hard-gate* rung of remediation needs realtime;
  observe / alert / post-hoc memory-marking run fine offline.
- **6 taxes 1 too.** Each new message type also needs its decomposition step
  audited, not just its judge re-calibrated.

## Sequencing stance — deferred, deliberately

The tempting next move is to climb axis 3b (start acting — alert / soft-gate) on
the surface we already trust: a verifier nobody acts on is just telemetry. That is
held back on purpose. Advancing an **action policy** before the **measurement** is
fully specified — before axis 6 (decomposition error) is on the board and axis 3a
detection reach is separated from 3b remediation — means optimising what we *do*
about failures on top of a detector whose blind spots aren't yet mapped. First
finish specifying detection (split 3a/3b, add axis 6); then re-derive which action
policy is worth building.

An earlier draft named post-hoc **contamination control** (mark a rejected claim's
memory item untrustworthy) as the one cheap exception that needs no new detection
maturity. **That was wrong on the facts** — it presumed a durable, recallable
memory item and a persisted per-claim reject verdict, and the code has neither (see
the axis-3b note above: `ask_about_content` writes nothing recall-visible, and the
judge's per-claim verdicts are aggregated away). Contamination control is real, but
it is *downstream* of the typed-claim capture substrate, not a free parallel move.

With that exception removed, the cheapest **genuinely-ready** next move is on
**axis 1 → the initial fetch narrative summary**. It is the most-heard surface (a
summary is spoken on every fetch; drill-down is comparatively rare) and currently
unverified — a known silent-failure risk on a load-bearing surface, which the OS
framing's reliability circuit-breaker (§9.1) says to name before building further
depth on top of it. It grades against the **same** source-faithfulness reference as
`ask_about_content`, so it forces **no** axis-4 move — but the summary is free prose,
not claim-decomposed, so it does owe an axis-6 decomposition step and its own axis-5
gold + calibration. That is the honest cost, and it is smaller than any move that
also changes the reference type.

**Build it grounded-by-construction, not judge-on-prose.** The cheaper route is to
restructure summary *generation* the way the drill-down works — emit claims each
cited to a numbered source unit first, then speak only prose that projects them — so
there is less to verify, rather than bolting a post-hoc judge onto free prose. Two
external priors point the same way: a code-verification prior-art talk (Sonar,
"constraints at generation beat afterthought review"), and KP's own extraction-
fidelity baseline (~93% claim-level grounding, residual failures being fact-slot
hallucinations from training-data priors) which already names an un-built citation-
in-schema mitigation. This still owes the axis-5 gold + axis-6 decomposition above;
it changes *how* the summary is produced, not whether it needs calibrating.

## Provenance

Frame drafted 2026-08-03 alongside the PR #471 ship. Structure revised the same
day after an adversarial second-opinion pass (Codex, read-only): the original
draft had five axes and collapsed detection with remediation into one; the review
split that axis, added the unit-of-judgment axis (6), loosened the
timing↔action coupling, and flagged voice-delivery + answer-quality as separate
tracks rather than a sixth axis. Those changes are folded in above.

Revised 2026-08-05 after a code trace corrected a factual error: the original
sequencing named post-hoc contamination control as a cheap, ready next move on the
premise that `ask_about_content` answers land in durable recallable memory. They do
not — the answer is spoken plus a `core_llm_calls` telemetry row nothing recalls,
and per-claim reject verdicts are aggregated away, not persisted. Contamination
control was therefore reclassified as downstream of typed-claim capture, and the
narrative-summary scope move (axis 1) named as the cheapest genuinely-ready step.
