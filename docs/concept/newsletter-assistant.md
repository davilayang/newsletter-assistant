# Personal Knowledge OS — `newsletter-assistant` trajectory (per-repo)

This file captures **`newsletter-assistant`'s perspective and current
trajectory** within the personal-knowledge-OS. It does NOT carry the
OS-wide concept, ramps, or decision rubric — those live in the
canonical framing at `~/GitHub/design-hub/personal/knowledge-os/framing.md`, not
imported into `newsletter-assistant`'s `CLAUDE.md`.

`newsletter-assistant`'s `CLAUDE.md` `@`-imports this per-repo trajectory
file, which lives in this repo.

## This repo's role in the OS

`newsletter-assistant` is the **real-time agent layer**. Voice agent
(LiveKit STT/LLM/TTS), screen UI (NiceGUI), MCP server, thinking-partner
response shaping, memory-retrieval consumer, grounding and verification
of what it says, mobile wrapper (Capacitor Android).

This repo *consumes* what `knowledge-pipeline` produces — entity and
concept memory, indexed vectors, durable retention artifacts — and that
consumption is live, not shallow snippets.

It **no longer owns fetch or extraction**. Fetch cut over at 0.37.0;
extraction followed at 0.51.0 (`POST /v1/extract`), and NA's own
extraction prompts plus the A/B harness that raced them were deleted at
0.52.3. What remains on this side is the validation contract —
`core.extraction.schemas` checks kp's response against `TopicCard` /
`Followups` — and the renderer that turns kp's json back into headed
text for the agent to speak.

The ingestion source-of-truth is kp's `queue.db`, read directly through
the `kp_queue_cache` tier. NA's own content store is `corpus.db`
(renamed from `raw_store.db` at 0.46.0) — a rebuildable cache, not the
authoritative extraction store. It sits in a three-DB topology beside
`sessions.db` (prunable) and `user_model.db` (durable, never pruned),
split at 0.46.0.

## Current architectural split

The best current model is a **two-layer system**:

1. **Thinking-partner front door**
   - chooses the best angle for the current turn
   - ties content back to the user's work when relevant
   - asks better next questions for focus, application, or comparison
2. **Second-brain memory back end**
   - preserves durable identity, session memory, concept memory, and
     workflow memory over time
   - retrieves and surfaces the right past knowledge when it improves
     the current turn

The front door was built around three turn-time primitives. **All three
are now off or replay-only, each turned off by a measurement**, and that
result is itself the finding:

- **Topic Card** — prepared content memory for the fetched item.
  `INJECT_TOPIC_CARD` defaults `false` since 0.46.8. A card-ablation eval
  over 17 real production under-retrieval turns found the system-role
  card structurally out-ranks the tool-role source and *suppressed*
  verified retrieval — authority inversion, not a tuning problem.
- **Profile Card** — compact stable user memory. `INJECT_PROFILE_CARD`
  defaults `false` since 0.46.17. It had been injected as top-authority
  system memory for a long time with no evidence it helped, and carries
  the same inversion risk proven for the Topic Card.
- **Response Policy** — the turn-time control object. Survives as a
  library object only: `assembly.compose_policy_injection` is documented
  replay-only, and `policy_log` has no production writer.

What replaced them is not a fourth primitive but **prompt-side turn
discipline**: the `main_agent` prompt now carries 58 id-anchored rules
(`<!-- policy_id: ... -->`, 0.52.0), 28 of them guarded by a merge-gate
probe, and the primary backend runs at `reasoning_effort: high` (0.49.0)
so the agent can ration material across turns rather than monologue.

## Where we are on the journey (this repo)

Status as of **2026-10-08**, release 0.55.0. Derived from
`newsletter-assistant`'s CHANGELOG.md and verified against its tree.
Refresh when this drifts — the previous status line stood at 2026-07-07
for ten releases and went materially wrong.

- **Mode inference is deferred.** Reception or Reach is set only by what
  the user says; inferring it from session shape or device signals
  (CarPlay, fitness mode) is not built (framing §3).
- **Working today.** Voice-first fetch, delivery and follow-up Q&A over
  fetched content; notes and briefs capture. Delivery is now paced: the
  agent speaks one idea with at most one specific and stops
  (`main_agent` v9, 0.49.0), and as of v10 (0.54.0) it names what it is
  leaving when the user moves on, offers it, and waits.
- **Recall is multi-lane and reads kp's processed products.** Five lanes
  in one `recall` tool — saved articles, past conversations, notes, the
  entity wiki (0.42.0), queued briefs (0.43.0) — run in parallel, with
  the wiki line hedged by source count rather than gated. Entities
  carrying user-produced synthesis are marked (0.46.1).
- **Grounding shipped as a subsystem, not a rule.** `ask_about_content`
  returns a structured answer whose statements cite numbered source
  units; the citation join is single-writer across production and eval
  so the two cannot drift. It is observe-only — traced, scored, never
  gating a turn. Design record in `docs/verification/`.
- **The articulation coach is built but has not yet worked in
  production.** A multi-turn coaching AgentTask in its own voice (0.44.0,
  working from 0.48.4) exists so that the *user* articulates the
  application. In production it never produced a mapping: 23 coach
  handbacks by 2026-10-08, none `done`, mostly because it was handed
  "show me" requests and the user refused to be questioned instead of
  answered. Since 0.55.0 (`main_agent` v11) it opens only on an explicit
  request to be coached or questioned. That is containment. The redesign
  is tracked in newsletter-assistant issue #580: three modes (Apply,
  Build, Solve), delivery first and then an offer of the matching mode,
  a handoff brief written by the voice agent, and the user's framework
  or mapping saved with `user` provenance.
- **An eval apparatus exists and gates merges.** Runtime session scores
  posted to Langfuse; two merge gates (`turn_decisions`,
  `answer_faithfulness`), with a multi-step tool chain checked as one
  decision per step; two grader-validation suites;
  a committed ledger mapping each prompt rule to the probe guarding it
  (0.52.0). CI runs `poe check` on every PR (0.51.3), though a private
  repo without required checks cannot block on it. Probe cases carry a
  provenance tag (invented, real line moved to another context, or
  verbatim session) that a script checks against production (0.55.0).
- **Storage settled into three DBs** (0.46.0): `corpus.db` rebuildable,
  `sessions.db` prunable, `user_model.db` durable. The legacy `turns`
  table was cut over to an ordered `events` timeline in the same
  release — Phase 3 of that refactor is **done**, not pending.
- **Aspirational — capture, not probing.** The agent probes; what it
  still does not do is *capture* what the user produced. No NA code path
  writes a typed `user_claim`. Surfacing landed (0.46.1, reading kp's
  provenance classes); the write side is the gap.

## What we have learned recently

Findings that now shape the design. The first two **reverse** what this
file previously recorded — both were turned over by ablations run after
2026-07-07.

1. **Prepared cards lose to the grounded source on the live turn.** The
   old finding was "topic matters more than profile". The card-ablation
   eval (0.46.8, 17 production under-retrieval turns) found the opposite
   problem: a Topic Card injected at `role="system"` structurally
   out-ranks the tool-role source it was meant to support, and suppresses
   verified retrieval. Authority position beat content quality.
2. **Profile memory has no demonstrated live-turn benefit.** It was
   injected as top-authority system memory for a long time; when that was
   finally questioned (0.46.17) there was no evidence it helped, so it
   was turned off rather than tuned.
3. **Raw memory retrieval is weak.** Unchanged and still true. Processed
   artifacts — judgments, open questions, project implications, concept
   links — are a better substrate than snippets.
4. **Give the model deliberation budget before engineering around its
   absence.** Raising `reasoning_effort` low → high (0.49.0) did what a
   round of prompt edits at low effort had not: the same delivery rules
   measured *worse* without it. Recorded as ADR-023.
5. **A behavioural rule needs a conversational trigger, or it must be
   structural.** A rule the prompt states but nothing prompts the agent
   to apply fires rarely. Measured: remainder language appeared in ≤7.3%
   of assistant turns while the rule requiring it was live. ADR-024, and
   what v10 implements by tying the rule to the moment the user moves on.
6. **Coaching follows delivery; it cannot replace it.** Nearly every
   request that opened the coach asked to be shown something ("turn this
   into a framework", "walk me through it"), and the user refused the
   questions that came instead of an answer: 23 handbacks, no mapping
   (0.55.0, issue #571). Framing §3.1 already says a requested
   demonstration is owed. The coach's place is after the content has been
   delivered, helping the user build or apply something themselves.
7. **Agent-written probes drift from production unless checked.** A probe
   described as "a recorded production failure, scripted as it actually
   happened" had the real user lines placed after a different talk, which
   changed what the case tested. Probe provenance is now declared per case
   and verified against production (0.55.0).

## Highest-leverage open gaps (this repo)

In rough priority. **The card/policy migration that used to head this
list is gone** — it was built, measured, and turned off; see finding 1
above. Pointing a session at it now misdirects toward a recorded
negative result.

1. **Capture user-produced claims.** The agent probes for articulation
   and the coach is meant to make the user produce it, but nothing writes it down
   as a typed `user_claim` with `user` provenance (framing §7). Without
   the write side, the articulation loop ends at the turn and compounds
   nothing. This is the single largest gap between what the OS says it
   does and what it does. The coach redesign (issue #580) plans the first
   write path: the user's framework or mapping saved with `user`
   provenance.
2. **Know what never reached the user.** Content is rarely revisited, so
   material the agent never delivered is lost. Measuring it needs
   claim-level delivery attribution, which does not yet clear a
   validation gate: two cross-family judges agreed with each other 35/35
   while agreeing with a human 7/10, and both counted material announced
   as forthcoming ("still ahead") as delivered. Deferred, not dropped.
3. **Processed session-memory artifacts.** Structured outputs from past
   sessions — judgments, open questions, recurring interests, project
   implications — as better retrieval targets than transcript snippets.
   Unchanged from the previous revision and still unbuilt.
4. **Connection-aware retrieval.** Only some turns should reach for past
   memory. `recall` currently runs all five lanes unconditionally; what
   is missing is the selector deciding when to stay local to the piece
   in hand and when to connect outward.
5. **Make the apply hand-off habitual.** `save_brief` stages it and the
   MCP server serves it, so the plumbing is done. Whether the user
   actually opens the CLI session is a behavioural question no code
   change answers.

## Decision rubric (lifted from canonical framing for convenience)

When evaluating any new work for this repo:

1. Does the *user* produce synthesis, or does the agent perform it for
   them?
2. Does it serve at least one exit ramp? (Apply via the external
   agentic-CLI hand-off OR retain via wiki / notes / vector)
3. Does it strengthen the second brain over time?
4. Is it voice-shaped where it should be?
5. Does it surface specifics over abstractions? (Named people,
   attributed quotes, numbers, concrete events — memory consolidates on
   hooks, and the dangerous changes are the ones that pass 1–4 while
   silently stripping them.)

PRs that strengthen an underbuilt or in-flight piece above beat PRs that
polish the already-working delivery layer.

## Cross-repo split to preserve

The growing separation of concerns should be:

- **`newsletter-assistant`**
  - low-latency voice interaction
  - turn-intent classification
  - topic-aware response shaping
  - selective retrieval of already-processed memory artifacts
- **`knowledge-pipeline`**
  - heavy post-session extraction
  - consolidation across sessions and content
  - concept / entity linking
  - promotion of repeated ideas into durable memory
  - optional validity / staleness maintenance over time

This split keeps the live agent fast while still letting the overall OS
become more memory-bearing over time.

## Where the design and the execution plans live

**Canonical OS-wide design** (design-hub, tracked, private):

- `~/GitHub/design-hub/personal/knowledge-os/framing.md` — purpose, exit ramps, decision rubric.
- `~/GitHub/design-hub/personal/knowledge-os/product-spec.md` — what the built version does.
- `~/GitHub/design-hub/personal/knowledge-os/design.md` — the design as built: shape,
  components by area, data flow, constraints.

Tracked design is the canonical reference for *what to build and why*.
Disposable execution handover (per-PR plans, in-flight implementation
specs) lives in `newsletter-assistant`'s gitignored `ai-plannings/` —
those files are expected to disappear once the work lands.
