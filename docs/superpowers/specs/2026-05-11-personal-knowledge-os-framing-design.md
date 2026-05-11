# Personal Knowledge OS — project framing design

**Status:** Validated through brainstorm 2026-05-11. Ready for CLAUDE.md update.
**Author:** brainstorming session (cyang + Claude Opus 4.7)
**Implements:** none — this is a framing/documentation change.

## Purpose

Replace the current "Project Overview" + "Two user jobs" section in `CLAUDE.md` with a tighter, more honest framing of the project's core concept. The new framing positions the project as a **personal knowledge OS with two compounding exit ramps**, surfaces the trajectory honestly (what works today vs. what's aspirational), and provides a decision rubric so the framing actually drives future work.

## Context — why this reframe

The project began as "voice AI to consume newsletters" — a practical shower-time / commute companion. Over the past few releases (extraction prompt iteration, eval flywheel design, research panel work, knowledge-pipeline sister project) the user's mental model has shifted: this is no longer a newsletter reader, it's the front-end of a personal knowledge OS that should make consumption *compound* into either applied capability or durable retrievable knowledge.

Today's CLAUDE.md doesn't reflect this shift. The current Project Overview reads as "voice agent that summarises newsletters" — accurate to v0.1, stale at v0.20.5. The "Two user jobs" block (added in PR #259 as part of main_agent.md prompt iteration) was a first attempt at the reframe but the user feedback was: "frame it better — that will become the core concept of the project."

Brainstorm output:
- **Pain that motivates the project (in priority):** (A) backlog dread + (C) passive consumption that doesn't compound, secondarily (B) recall failure.
- **User epistemology:** learning by doing — knowledge becomes real when applied. But not every topic admits immediate application (e.g. an RNA biology paper). Both paths must be honoured.
- **Truthful product state:** voice + summary + Q&A works; thinking-partner depth, recall quality, and the wiki layer are aspirational or in-flight.

## Validated framing — Framing 4 (synthesis)

**One-liner:** A personal knowledge OS — voice-first, designed so everything you consume either becomes something you built or something you'll still know precisely months later.

**Lead promise:** Consumption that compounds, two ways. The system makes content land somewhere durable — into applied capability (research panel + codebase access for hands-on topics) OR durable knowledge (entity wiki + structured notes + recall for pure-interest topics). Voice + thinking-partner dialogue is the universal front door over both paths.

**JTBD:** "When I encounter something worth my attention — whether it's a coding pattern I want to try, a science paper I want to absorb, or a podcast that changed how I think about a problem — help me engage with it actively now, and land it somewhere I can pull from later."

**Wedge vs. alternatives:**
- **Voice-first thinking partner during consumption** (Readwise/Mem are post-hoc; Notion AI works on what you wrote)
- **Two compounding exit ramps:** hands-on (research panel + codebases) AND durable retention (entity wiki + vector + notes)
- **A personal corpus that gets richer over time** — wiki pages updating across content, accumulating *your* reading history into something interrogable

**What "OS" means:** Not literal operating system — it's the orienting metaphor. Like an OS, the project has multiple surfaces (voice agent, MCP server, web UI, mobile PWA, research panel, eventually entity wiki views), shared state (raw_store + sessions + ChromaDB + entity wikis), and is designed for the user specifically (single-user, their taste, their priors).

## CLAUDE.md replacement — full text

The four sections below replace the current `## Project Overview` block and the `### Two user jobs (read this before designing prompts, evaluators, or features)` subsection added in PR #259.

### Section 1 — Project Overview

```markdown
## Project Overview

**A personal knowledge OS — voice-first, designed so everything you consume
either becomes something you built or something you'll still know precisely
months later.**

This project (`newsletter-assistant`) is the real-time agent layer. Its sibling
project ([`../knowledge-pipeline`](../knowledge-pipeline)) is the async
ingestion layer — owns entity-wiki synthesis from raw articles, RAG evaluation,
and vector store maintenance. Together they form one system: consumption +
thinking + retention + retrieval, with optional detour into applied work via
the research panel (Claude/Gemini CLI with codebase access).

The user is a single builder who learns by doing, consumes a lot of high-signal
content (newsletters, podcasts, YouTube talks, occasional research papers),
and wants their reading life to compound into projects shipped or knowledge
that stays.
```

### Section 2 — How compounding happens

```markdown
## How compounding happens — two exit ramps

Every piece of consumed content should land in one of two durable forms (or both):

**Ramp 1 — Apply (hands-on topics).** Read a coding pattern, an architecture
writeup, a new tool — open the research panel, point Claude/Gemini at the
relevant codebase (`data/codebases/`), try the idea immediately. The artifact
is code shipped or experiment run. Best for content where "doing" is available
right now.

**Ramp 2 — Retain (pure-interest or future-relevance topics).** Read an RNA
biology paper, a podcast on cultural trends, a research talk on something
tangential — the artifact is a structured note, an entity wiki page that
updates over time (via knowledge-pipeline), or a precise-enough memory that
can be recalled with vector + entity-graph search months later.

**The thinking-partner layer (in progress) is the front door over both ramps.**
Today: voice + dialogue delivers summary and answers follow-up questions about
fetched content. Direction: probing the user's understanding, connecting new
content to prior reading, surfacing tensions worth noticing, pushing back on
weak arguments. The richer the engagement gets over time, the better the ramp
output.

What the agent surfaces *now* during dialogue becomes what the user can apply
or recall *later*. Abstractions evaporate; named people, attributed quotes,
specific numbers, and concrete examples persist.
```

### Section 3 — Where we are on the journey

```markdown
## Where we are on the journey

This framing describes the destination. Reality today:

- **Working today:** Voice-first fetch + summary delivery + follow-up Q&A
  within the fetched content. Sub-agent extraction shipped at v0.20.5 with
  rich structured output. Notes capture works.
- **Aspirational — the "thinking partner" depth:** Today the agent reads
  and answers questions; it doesn't yet probe the user's understanding,
  connect new content to prior reading, surface tensions worth noticing,
  or push back on weak arguments. The upgrade from summary-reader to
  genuine thinking partnership is on the roadmap and is what most of the
  prompt + eval work is pulling toward.
- **Built but underused:** Research panel (Ramp 1 application). The bridge
  from consumption to code exists; making it a habitual move is still in
  progress.
- **Built but underwhelming:** Recall (Ramp 2 retrieval). Currently naive
  vector search; needs entity-graph integration with knowledge-pipeline's
  wikis and better cross-content linking.
- **In-flight in knowledge-pipeline:** Entity wiki synthesis (Ramp 2
  retention's durable form). When this lands, "what do I know about X?"
  gets a single accumulating answer instead of a list of snippets.

PRs that strengthen one of the underbuilt, aspirational, or in-flight
pieces above are higher-leverage than PRs that polish the already-working
summary/Q&A layer.
```

### Section 4 — Decision rubric for future work

```markdown
## Decision rubric for future work

When evaluating a PR, feature, prompt change, or architectural decision, ask:

1. **Does it move us toward thinking-partner depth?** (vs. polishing the
   already-working summary/Q&A layer — bias toward closing the gap)
2. **Does it serve at least one exit ramp?** (Application via research panel
   OR retention via wiki/notes/vector)
3. **Does it strengthen the second brain over time?** (Entity wikis, vector
   store quality, structured notes, cross-content links)
4. **Is it voice-shaped where it should be?** (Don't add screen-only features
   when voice is the primary interface for that flow)

Work that doesn't pass any of these probably isn't worth doing right now. Work
that strengthens an underbuilt, aspirational, or in-flight piece (per the
trajectory above) beats work that polishes the already-working layer.
```

## Implementation notes

- Single file edited: `CLAUDE.md`.
- The four new sections replace the existing `## Project Overview` block (currently 5 lines) and the `### Two user jobs` subsection (currently 11 lines, added in PR #259's `d1cd2ed`). Net delta: ~70 added lines.
- Architecture tree, common commands, eval/MCP sections, environment setup, etc. — all unchanged.
- The OpenWolf header (`# OpenWolf` + `@.wolf/OPENWOLF.md`) stays at the top of the file, unchanged.
- Should ship as a standalone PR (small, focused, easy to revert if the framing doesn't stick after a few weeks of use). Do not bundle with feature work.
- No code changes, no test changes. CHANGELOG entry under `[Unreleased]` flagged as `Changed` — "Project framing in CLAUDE.md reorientated around the personal-knowledge-OS concept with two compounding exit ramps."

## Out of scope (deliberate non-goals)

- This spec does NOT redesign any feature, prompt, scorer, or architecture. The framing only changes how future decisions are evaluated; existing code stays as-is.
- This spec does NOT update `services/agent/src/agent/prompts/main_agent.md` further. PR #259 already aligned the agent prompt with the user-job framing; no additional change needed.
- This spec does NOT update `EVALS.md` or per-package READMEs. They describe their respective subsystems' mechanics, not the project's core concept. If they drift from the framing later, fix them then.
- This spec does NOT add a "vision document" or roadmap separate from CLAUDE.md. The framing belongs in CLAUDE.md so every session sees it; a separate vision doc is one more thing to keep in sync.

## Decision rubric self-test

Apply the proposed Section 4 rubric to this very change:

1. **Move toward thinking-partner depth?** Indirectly yes — the framing biases all future prompt/eval work toward closing the gap.
2. **Serve at least one exit ramp?** Yes — the framing names both ramps so future PRs can be checked against them.
3. **Strengthen the second brain over time?** Indirectly yes — by making knowledge-pipeline a first-class part of the project's identity rather than a sidecar, work on the wiki layer becomes more natural.
4. **Voice-shaped where it should be?** N/A — this is a doc change, not a feature.

Passes 3/4. The framing change itself is justified by its own rubric.
