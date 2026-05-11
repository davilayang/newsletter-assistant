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

## File layout — where the framing lives

The framing splits across two files per repo:

- **`docs/concept/personal-knowledge-os.md`** — Sections 1, 2, 3 (Project
  Overview / How compounding happens / Where we are on the journey). The
  vision, the trajectory. Imported into CLAUDE.md via Claude Code's
  `@-import` syntax (same mechanism as the existing `@.wolf/OPENWOLF.md`
  import on line 3 of the current CLAUDE.md), so every session sees it.
- **`CLAUDE.md`** — Section 4 (Decision rubric) inline; brief import header
  for Sections 1-3. Section 4 stays inline because it's operational
  guidance — the direct "should I build this?" test for an active session.

Per-repo: each repo has its OWN `docs/concept/personal-knowledge-os.md`
(NOT a shared canonical doc across repos — that was rejected). Section 3
is project-specific to begin with, so the files diverge by design. The
universal Sections 1, 2, and the rubric reference in Section 4 stay in
sync only when the concept fundamentally changes (rare).

Why this layout:
- CLAUDE.md is already long (~340 lines covering operations, conventions,
  architecture). Inlining ~70 more lines of vision dilutes its operational
  value and mixes slow-churn vision content with fast-churn ops content.
- Vision changes rarely; operations change often. Splitting them respects
  different maintenance cadences.
- `@-import` keeps the framing guaranteed-visible in every session (same
  as inline) while letting it live in its own file.
- A plain reference (`See docs/...`) without `@-import` was rejected —
  Claude wouldn't auto-load the file, only see the link.

## newsletter-assistant — file contents

Sections 1-3 go into `docs/concept/personal-knowledge-os.md`; Section 4
goes inline into `CLAUDE.md` plus a brief import header replacing the old
Project Overview block.

**`CLAUDE.md` gets:** a brief `## Project Overview` block with the
`@docs/concept/personal-knowledge-os.md` import directive and a 2-line
note, then Section 4 (Decision rubric) inline, then the rest of the file
unchanged (Changelog, Documentation conventions, Git Workflow, etc.).

**`docs/concept/personal-knowledge-os.md` gets:** Sections 1, 2, 3 in
full — the vision, the two-ramp compounding model, and the trajectory
(honest about what works today vs. aspirational vs. in-flight).

The four sections for reference:

### Section 1 — Project Overview

```markdown
## Project Overview

**A personal knowledge OS — voice-first, designed so everything you consume
either becomes something you built or something you'll still know precisely
months later.**

This project (`newsletter-assistant`) is the real-time agent layer. Its sibling
project (`knowledge-pipeline`) is the async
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

## Implementation across both projects

The framing applies to **both** repos in the personal-knowledge-OS system:

- `newsletter-assistant/CLAUDE.md` — real-time agent layer
- `../knowledge-pipeline/CLAUDE.md` — async ingestion + synthesis + retrieval infra layer

**Why both, not just one:** the framing's value is consistent decision-making. If only newsletter-assistant has it, future Claude sessions in knowledge-pipeline will drift. The two projects ARE one system per the framing — separating their concept docs guarantees the framing decays.

**Strategy: inline copy in each, not a shared canonical doc.** Sections 1–2 and 4 are nearly identical across both files (the universal framing); Section 3 is project-specific (each repo has its own working/aspirational state). Section 4 item 4 also differs slightly — newsletter-assistant gets "voice-shaped where it should be"; knowledge-pipeline gets "personal-corpus-of-one shape" since it has no voice surface.

The drift cost is low because the *concept* should be stable; only the project-specific bullets evolve. A shared canonical doc was considered and rejected — neither repo is the natural home, and a third repo just for this would be over-engineering.

## newsletter-assistant — CLAUDE.md notes

- Architecture tree, common commands, eval/MCP sections, environment setup, etc. — all unchanged.
- The OpenWolf header (`# OpenWolf` + `@.wolf/OPENWOLF.md`) stays at the top of the file, unchanged.
- CHANGELOG entry under `[Unreleased]` flagged as `Changed` — see bullet wording in the implemented file.

## knowledge-pipeline — file contents

Sections 1-3 go into KP's `docs/concept/personal-knowledge-os.md`; Section 4
goes inline into KP's `CLAUDE.md` plus the brief import header replacing the
old Project Overview block. Architecture / Common Commands / DAG Versioning /
etc. all stay unchanged.

### KP Section 1 — Project Overview

```markdown
## Project Overview

**A personal knowledge OS — voice-first, designed so everything you consume
either becomes something you built or something you'll still know precisely
months later.**

This project (`knowledge-pipeline`) is the async ingestion and synthesis layer.
Its sibling project (`newsletter-assistant`) is
the real-time agent layer (voice agent, MCP server, web UI). Together they
form one system: consumption + thinking + retention + retrieval, with optional
detour into applied work via the research panel (Claude/Gemini CLI with
codebase access — owned by newsletter-assistant).

This repo's contribution: turn raw consumed content (articles, sessions,
research output, notes) into the durable second-brain substrate — periodically
backed up, indexed for semantic recall, and synthesised into entity wiki pages
that accumulate across content over time.

The user is a single builder who learns by doing, consumes a lot of high-signal
content, and wants their reading life to compound into projects shipped or
knowledge that stays.
```

### KP Section 2 — How compounding happens

```markdown
## How compounding happens — two exit ramps

Every piece of consumed content should land in one of two durable forms (or both):

**Ramp 1 — Apply (hands-on topics).** Read a coding pattern, an architecture
writeup, a new tool — open the research panel (in newsletter-assistant), point
Claude/Gemini at the relevant codebase, try the idea immediately. The artifact
is code shipped or experiment run.

**Ramp 2 — Retain (pure-interest or future-relevance topics).** Read an RNA
biology paper, a podcast on cultural trends, a research talk on something
tangential — the artifact is a structured note (newsletter-assistant), an
**entity wiki page that updates over time** (synthesised in this repo by the
`synthesize_wiki` pipeline), or a precise-enough memory that can be recalled
with vector + entity-graph search months later.

**This repo owns Ramp 2's durable substrate.** Indexing pipeline turns articles
into Chroma vectors used by newsletter-assistant's `recall` tool. Wiki
synthesis pipeline turns raw content into accumulating entity pages. Backup
pipeline keeps the SQLite/Chroma sources snapshot-recoverable. Retrieval eval
harness measures how well the substrate actually delivers recall.

What gets indexed/synthesised here determines what newsletter-assistant's voice
agent can pull back into a session weeks later. Abstractions evaporate; named
people, specific numbers, and concrete examples persist — so the wiki
synthesis prompt, the chunking strategy, and the embedding choice all matter
to the final user-facing recall quality.
```

### KP Section 3 — Where we are on the journey

```markdown
## Where we are on the journey

This framing describes the destination. Reality today in this repo:

- **Working today:** Backup pipelines for raw_store / sessions / research
  (date-partitioned, scheduled). Wiki synthesis pipeline (first version,
  date-partitioned, scheduled). Domain layer covering raw_store / sessions /
  research / notes — sources are interchangeable in ingestion loops.
- **Built but no consumer yet:** Wiki synthesis. Wiki pages accumulate in
  `data/wiki/` but newsletter-assistant doesn't read them yet — the bridge
  from wiki synthesis to the voice agent's recall flow is THE open piece on
  this side, and arguably the highest-leverage gap in the whole system.
- **In flight:** Index pipeline (raw_store → Chroma) — the path that turns
  fetched articles into vectors used by newsletter-assistant's `recall` tool.
  Retriever and generation evals — first cuts of the eval harness exist
  (Recall@5 / MRR@10 / nDCG@10 over a 166-pair labelled set), but iteration
  on what they measure and how the results actually drive production
  retrieval is ongoing.
- **Earlier design, not yet merged into the pipeline plan:** A workbench
  surface for testing retrieval-strategy scores standalone. Worth revisiting
  once the index pipeline and evals stabilise — the design intent (try
  strategies → measure → promote winners) is sound but the integration with
  production hasn't been designed yet.
- **Cross-corpus retrieval still aspirational:** Sessions, research, and
  raw_store sources are read at the domain layer, but ranking across them
  coherently (weighting "what's in your reading history" vs "your past
  conversations" vs "what you noted") is not built.

PRs that close the wiki-consumer gap, push the index pipeline + evals toward
driving production retrieval, or improve cross-corpus retrieval are
higher-leverage than PRs that polish the already-working backup or synthesis
layers.
```

### KP Section 4 — Decision rubric for future work

```markdown
## Decision rubric for future work

When evaluating a PR, feature, pipeline change, or architectural decision, ask:

1. **Does it move us toward thinking-partner depth?** (Better recall quality,
   more useful entity wiki pages, sharper cross-content connection — all feed
   back into newsletter-assistant's ability to be a thinking partner)
2. **Does it serve at least one exit ramp?** (Application: smoother bridges
   from corpus to research panel. Retention: better wiki pages, better
   indexing, better retrieval, better cross-corpus joins.)
3. **Does it strengthen the second brain over time?** (This repo IS most of
   the second brain — wikis, indices, retrieval evaluation. Most work here
   will pass this test by default; the sharper question is *which* part of
   the second brain it strengthens, and whether it closes a current gap.)
4. **Does it serve the personal-corpus-of-one shape?** (vs. generic
   multi-tenant pipeline patterns — this is one user's reading life, not a
   SaaS. Don't build for hypothetical scale.)

Work that doesn't pass any of these probably isn't worth doing right now.
Work that strengthens an underbuilt or in-flight piece (per the trajectory
above) beats work that polishes the already-working layer.
```

KP CHANGELOG entry under `[Unreleased]` flagged as `Changed` — "Project framing in CLAUDE.md reoriented around the personal-knowledge-OS concept with two compounding exit ramps."

## Out of scope (deliberate non-goals)

- This spec does NOT redesign any feature, prompt, scorer, pipeline, or architecture. The framing only changes how future decisions are evaluated; existing code in both repos stays as-is.
- This spec does NOT trigger refactor work today. Applying the rubric retroactively surfaces growth areas worth investing in next — in newsletter-assistant: thinking-partner depth, recall quality. In knowledge-pipeline: wiki-consumer bridge, completing the index pipeline + evals so they drive production retrieval, and eventually cross-corpus retrieval ranking. None warrant a refactor right now. Refactors should emerge naturally if/when growth in those areas hits the limits of the current architecture.
- This spec does NOT update `services/agent/src/agent/prompts/main_agent.md` further. PR #259 already aligned the agent prompt with the user-job framing; no additional change needed.
- This spec does NOT update `EVALS.md`, per-package READMEs in either repo, or KP's `documents/` reference docs. They describe their respective subsystems' mechanics, not the project's core concept. If they drift from the framing later, fix them then.
- This spec does NOT add a "vision document" or roadmap separate from each project's CLAUDE.md. The framing belongs in CLAUDE.md so every session sees it; a separate vision doc is one more thing to keep in sync.
- This spec does NOT introduce a SHARED `docs/concept/personal-knowledge-os.md` that both repos link to (cross-project doc dependencies are fragile). Each repo has its own per-repo copy at `docs/concept/personal-knowledge-os.md`, imported into that repo's `CLAUDE.md` via `@-import`. This is Option 3 — extract + per-repo `@-import` — not a shared canonical doc.

## Decision rubric self-test

Apply the proposed Section 4 rubric to this very change:

1. **Move toward thinking-partner depth?** Indirectly yes — the framing biases all future prompt/eval work toward closing the gap.
2. **Serve at least one exit ramp?** Yes — the framing names both ramps so future PRs can be checked against them.
3. **Strengthen the second brain over time?** Indirectly yes — by making knowledge-pipeline a first-class part of the project's identity rather than a sidecar, work on the wiki layer becomes more natural.
4. **Voice-shaped where it should be?** N/A — this is a doc change, not a feature.

Passes 3/4. The framing change itself is justified by its own rubric.
