# Personal Knowledge OS — project framing

This file is auto-imported into `CLAUDE.md` via Claude Code's `@-import`
syntax, so it lands in every session's context. Edit here, not in CLAUDE.md.

The framing applies to BOTH this repo (`newsletter-assistant`, the real-time
agent layer) and the companion repo `knowledge-pipeline` (the async
ingestion + synthesis layer). Each repo keeps its own copy of this file —
sync only when the framing fundamentally changes.

---

## Project Overview

**A personal knowledge OS — voice-first, designed so everything you consume
either becomes something you built or something you'll still know precisely
months later.**

This project (`newsletter-assistant`) is the real-time agent layer. Its sibling
project (`knowledge-pipeline`) is the async ingestion layer — owns entity-wiki
synthesis from raw articles, RAG evaluation, and vector store maintenance.
Together they form one system: consumption + thinking + retention + retrieval,
with optional detour into applied work via the research panel (Claude/Gemini
CLI with codebase access).

The user is a single builder who learns by doing, consumes a lot of high-signal
content (newsletters, podcasts, YouTube talks, occasional research papers),
and wants their reading life to compound into projects shipped or knowledge
that stays.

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
