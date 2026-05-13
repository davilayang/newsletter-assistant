# Personal Knowledge OS — newsletter-assistant trajectory (per-repo)

This file captures **`newsletter-assistant`'s perspective and current
trajectory** within the personal-knowledge-OS. It does NOT carry the
OS-wide concept, ramps, or decision rubric — those live in the
canonical framing at `~/GitHub/data-context-builder/documents/personal-knowledge-os/framing.md`,
auto-imported into this repo's `CLAUDE.md`.

This repo's `CLAUDE.md` `@`-imports both: the OS-wide framing **and**
this per-repo trajectory file.

## This repo's role in the OS

`newsletter-assistant` is the **real-time agent layer**. Voice agent
(LiveKit STT/LLM/TTS pipeline), screen UI (NiceGUI), MCP server,
sub-agent extraction (the cheap LLM that summarises fetched content
into structured sections), lens / memory system, research panel
(Claude/Gemini CLI on user's codebases), mobile wrapper (Capacitor
Android).

This repo *consumes* what `knowledge-pipeline` produces (entity wikis,
indexed vectors, theme synthesis) — but most of that consumption isn't
wired yet (see "Highest-leverage open gap" below). It *produces*
sub-agent extractions written to `data/raw_store.db.extractions`, which
are the source-of-truth that both repos derive richer layers from.

## Where we are on the journey (this repo)

This repo's status as of 2026-05-12. Refresh when this drifts from
reality.

- **Working today:** Voice-first fetch + summary delivery + follow-up
  Q&A within the fetched content. Sub-agent extraction shipped at
  v0.20.5 with rich structured output (Core idea / What's new / Named
  concepts / Likely follow-up questions + adaptive sections). v0.20.7
  shipped agent-side integration of the richer extraction. Notes
  capture works.
- **Aspirational — the "thinking partner" depth:** Today the agent
  reads and answers questions; it doesn't yet probe the user's
  understanding, connect new content to prior reading, surface tensions
  worth noticing, or push back on weak arguments. The upgrade from
  summary-reader to genuine thinking partnership is on the roadmap and
  is what most of the prompt + eval work is pulling toward. The OS-wide
  design — eight-signal taxonomy + grounding rule + latency tiers +
  wave sequencing — lives in the cross-project hub's
  `architecture.md`. Current execution handover for this work lives
  in this repo's `ai-plannings/` (see `ai-plannings/STATUS.md` for
  the entry point).
- **Built but underused:** Research panel (Ramp 1 application). The
  bridge from consumption to code exists; making it a habitual move is
  still in progress.
- **Built but underwhelming:** Recall (Ramp 2 retrieval). Currently
  naive vector search over raw chunks; needs entity-shape integration
  with `knowledge-pipeline`'s wikis and better cross-content linking.
- **In flight (this repo side):** Lens Phase 2 — three-layer
  context-injection redesign (L1 identity strip / L1.5 session-seeded
  fact pack / L2 `get_profile` tool). Phase 3.1 (consolidation
  distiller producing prose-shape facts) is critical-path for the
  thinking-partner work's Wave 6. Execution handover for this lives
  in `ai-plannings/`.
- **In flight (sibling-repo dependency):** Entity wiki synthesis
  (Ramp 2 retention's durable form, owned by `knowledge-pipeline`).
  Bridge design landed 2026-05-13 (hub architecture.md §8.3,
  ADR-013); consumer-side wiring queued for Wave 6 of the
  probing-thinking-partner sequencing — see this repo's
  `ai-plannings/` for the execution stub.

## Highest-leverage open gaps (this repo)

The pieces that move the needle most for a thinking-partner OS, in
rough priority:

1. **Wiki → recall bridge consumer-side wiring (Wave 6).** Design
   landed at the hub (architecture.md §8.3, ADR-013); four read
   paths over a mounted `knowledge-pipeline/data/wiki/`. Execution
   stub queued in this repo's `ai-plannings/`. Until the wiring
   ships, Ramp 2 retention still answers "what do I know about X?"
   with vector snippets only.
2. **Probing-thinking-partner Wave 1.** Ship the chips on screen
   (Signal 1 + 5) + the latency-tier acknowledged-pause phrasings
   (§5.2 of the probing spec). Cheapest user-felt change.
3. **Probing-thinking-partner Wave 2.** Add `Tensions / unresolved`
   to v3 extraction; wire Signal 2 (asymmetric within-content
   pushback). Sharpest user-felt change.
4. **Lens Phase 3.1 prose-shape facts.** Critical-path dependency for
   probing-thinking-partner Wave 6. Without it, Signal 4 (unprompted
   noticing) and Signal 7 (voice scratchpad) can't ship cleanly.

## Decision rubric (lifted from canonical framing for convenience)

When evaluating any new work for this repo:

1. Does it move toward thinking-partner depth?
2. Does it serve at least one exit ramp? (Apply via research panel OR
   retain via wiki / notes / vector)
3. Does it strengthen the second brain over time?
4. Is it voice-shaped where it should be?

PRs that strengthen one of the underbuilt, aspirational, or in-flight
pieces above are higher-leverage than PRs that polish the
already-working summary / Q&A layer.

## Where the design and the execution plans live

**Canonical OS-wide design** (tracked, hub):

- `~/GitHub/data-context-builder/documents/personal-knowledge-os/framing.md`
  — purpose, exit ramps, decision rubric.
- `~/GitHub/data-context-builder/documents/personal-knowledge-os/architecture.md`
  — system architecture, rules, depth-signal taxonomy, compounding
  loop, cross-repo coordination, wave sequencing.

**Execution handover** (gitignored, this repo):

- `ai-plannings/STATUS.md` — the entry point listing currently active
  vs done execution plans.
- `ai-plannings/*.md` — date-prefixed execution-shape specs. Disposable
  handover docs for whoever picks up the work next.
- `ai-plannings/done/*.md` — shipped or cancelled plans, kept for
  historical context.

Tracked design is the canonical reference for *what to build and why*;
execution handover is the disposable record of *how a particular push
will land*. The canonical doesn't depend on the execution layer —
specific filenames are intentionally not named here, because they
come and go.
