# Personal Knowledge OS — framing reorientation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the project-overview framing in two CLAUDE.md files (newsletter-assistant + knowledge-pipeline) with the validated "personal knowledge OS, two compounding exit ramps" framing. Two independent PRs, one per repo.

**Architecture:** Pure documentation change. Inline copy of the framing in each CLAUDE.md (no shared canonical doc per the spec — drift cost accepted). Sections 1, 2, 4 share text across both files; Section 3 (trajectory) and Section 4 item 4 are project-specific.

**Tech Stack:** None — markdown edits + git workflow.

**Spec reference:** `docs/superpowers/specs/2026-05-11-personal-knowledge-os-framing-design.md` (committed on branch `project-framing-reorientation`).

---

## File map

**newsletter-assistant repo (`/Users/cyyang/GitHub/newsletter-assistant/`)**
- Modify `CLAUDE.md` — replace the 5-line `## Project Overview` block (currently lines 11–15) with 4 new sections (~70 added lines). All other content (OpenWolf header, Documentation conventions, Git Workflow, Package Manager, Architecture tree, etc.) unchanged.
- Modify `CHANGELOG.md` — add one bullet under `[Unreleased]` `### Changed`.

**knowledge-pipeline repo (`/Users/cyyang/GitHub/knowledge-pipeline/`)**
- Modify `CLAUDE.md` — replace the 1-line `## Project Overview` (currently line 5) with 4 new sections. All other content (Git Workflow, Package Manager, Common Commands, DAG Versioning, Architecture, etc.) unchanged.
- Modify `CHANGELOG.md` — add one bullet under `[Unreleased]` `### Changed`.

---

## Sequencing & PR-order interaction

**Two PRs, independent code-wise.** Open them in either order.

**Recommended sequence:**
1. **PR A first: newsletter-assistant CLAUDE.md** (this repo, branch `project-framing-reorientation` already exists with the spec doc committed)
2. **PR B second: knowledge-pipeline CLAUDE.md** (new branch on the sibling repo)

**Interaction with the open PR #259 (`main-agent-richer-extraction-followup`):**
PR #259 added a `### Two user jobs` subsection to newsletter-assistant CLAUDE.md (lines 11–25 on its branch). The new framing supersedes that block. Two clean paths:

- **Path 1 (preferred):** Merge this framing PR (PR A) FIRST. Then rebase PR #259 against main and drop the now-redundant `### Two user jobs` subsection during conflict resolution.
- **Path 2:** Merge PR #259 FIRST. Then PR A's CLAUDE.md edit must additionally remove the `### Two user jobs` subsection as part of the replacement. Task A2-bis below covers this.

The plan assumes Path 1 (merge framing PR first). Task A6 includes a check: if PR #259 has already merged before you push PR A, swap to Path 2 instructions.

---

## PR A — newsletter-assistant

**Branch:** `project-framing-reorientation` (already exists, currently has the spec doc committed at `dfdf08b`/`5648f28`; new commits stack on top).

### Task A1: Replace the Project Overview block in CLAUDE.md

**Files:**
- Modify: `/Users/cyyang/GitHub/newsletter-assistant/CLAUDE.md` (replace lines 11–15)

- [ ] **Step 1: Verify the section to replace is the original 5-line Project Overview**

Run: `cd /Users/cyyang/GitHub/newsletter-assistant && sed -n '11,15p' CLAUDE.md`

Expected output:
```
## Project Overview

A personal knowledge assistant built in two phases:
- **Phase 1** — LiveKit voice agent that reads Gmail Medium newsletter emails each morning, summarises articles, answers questions, and takes notes
- **Phase 2** — Knowledge graph (separate repo: `knowledge-pipeline`) — Neo4j-based semantic search
```

If output does not match (e.g. PR #259 has merged and there's now a `### Two user jobs` subsection), STOP. Switch to Path 2 instructions below before proceeding.

- [ ] **Step 2: Replace the block using the Edit tool**

Use the Edit tool with these exact strings:

`old_string` (5 lines):
```
## Project Overview

A personal knowledge assistant built in two phases:
- **Phase 1** — LiveKit voice agent that reads Gmail Medium newsletter emails each morning, summarises articles, answers questions, and takes notes
- **Phase 2** — Knowledge graph (separate repo: `knowledge-pipeline`) — Neo4j-based semantic search
```

`new_string`:
````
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
````

- [ ] **Step 3: Verify the edit landed cleanly**

Run: `cd /Users/cyyang/GitHub/newsletter-assistant && grep -n '## Project Overview\|## How compounding\|## Where we are\|## Decision rubric\|## Documentation conventions' CLAUDE.md`

Expected: 5 lines of output, headings in this order: Project Overview, How compounding, Where we are, Decision rubric, Documentation conventions. The Documentation conventions section should still be in the file (we didn't accidentally delete anything below the replacement).

### Task A2-bis: ONLY IF Path 2 (PR #259 already merged before you start)

**Files:**
- Modify: `/Users/cyyang/GitHub/newsletter-assistant/CLAUDE.md` (additionally remove the `### Two user jobs` subsection that PR #259 added)

- [ ] **Step 1: Use the Edit tool to remove the now-redundant subsection**

`old_string`:
````
### Two user jobs (read this before designing prompts, evaluators, or features)

The agent serves a single user with two distinct jobs:

1. **Consume new knowledge** — voice-first absorption of newsletters, podcasts, YouTube. Hands-free, often on-the-go. The agent's value over the user just reading: voice (eyes-busy contexts), conversation (active absorption rather than passive listening), curation (highlight what's worth attention vs. generic summary).
2. **Recall past learnings** — retrieve something the user previously consumed, weeks or months later. The agent reaches into notes, vector store, session transcripts. Surfaces specific anchors (named people, attributed quotes, examples, numbers) — not just topics.

**These jobs are linked.** What the agent surfaces *now* (job 1) determines what the user can recall *later* (job 2). Abstractions evaporate from memory in a week; named people, attributed quotes, specific examples, and numbers stick. Every post-fetch response is implicitly building the recall index in the user's head.

This framing should drive prompt design, extraction-shape decisions, scorer design, and feature scoping — favour anchors over abstractions, named entities over topic labels, attributed specifics over hedged generalities. A response that says "the article argues for iterative retrieval" leaves nothing to grab onto a week later. A response that says "Leonie's talk on agentic search — they got 1.8× latency on the benchmark" gives three independent recall handles (named speaker, named technique, specific number).
````

`new_string`: (empty string — delete the block entirely)

If Path 2 doesn't apply (PR #259 still open), skip this task.

### Task A3: Add CHANGELOG entry

**Files:**
- Modify: `/Users/cyyang/GitHub/newsletter-assistant/CHANGELOG.md` (add bullet under `[Unreleased]`)

- [ ] **Step 1: Verify the [Unreleased] section is currently empty (or note its existing content)**

Run: `cd /Users/cyyang/GitHub/newsletter-assistant && sed -n '8,12p' CHANGELOG.md`

Expected: line 8 is `## [Unreleased]`, lines 9–10 are blank or contain the `---` divider, no other entries between `[Unreleased]` and `[0.20.5]`.

If `[Unreleased]` already has content, the new bullet goes ABOVE the existing entries.

- [ ] **Step 2: Use the Edit tool to add the bullet**

`old_string`:
```
## [Unreleased]

---

## [0.20.5] — 2026-05-11
```

`new_string`:
```
## [Unreleased]

### Changed

- **Project framing in `CLAUDE.md` reoriented around the personal-knowledge-OS concept with two compounding exit ramps** — apply (research panel + codebase) and retain (wiki + notes + vector). Adds a "Where we are on the journey" section honest about what works today vs. aspirational, and a 4-point decision rubric for evaluating future work. Same framing applied in companion repo `knowledge-pipeline`.

---

## [0.20.5] — 2026-05-11
```

- [ ] **Step 3: Verify**

Run: `cd /Users/cyyang/GitHub/newsletter-assistant && head -15 CHANGELOG.md`

Expected: `[Unreleased]` section now contains a `### Changed` subsection with the bullet, followed by `---` and `## [0.20.5]`.

### Task A4: Local rendered-markdown sanity check

- [ ] **Step 1: Open CLAUDE.md in a markdown viewer of choice (or render via `gh markdown-preview` / IDE preview)**

Visually confirm:
- All 4 new sections appear in order (Project Overview → How compounding → Where we are → Decision rubric)
- Bold/italic markers render correctly (no stray asterisks)
- Bullet lists render properly under "Where we are" and "Decision rubric"
- Existing sections below ("Documentation conventions" onwards) are untouched

If anything renders wrong, fix in CLAUDE.md before committing.

### Task A5: Commit on branch `project-framing-reorientation`

**Files staged:** `CLAUDE.md`, `CHANGELOG.md`

- [ ] **Step 1: Stage and commit**

Run:
```bash
cd /Users/cyyang/GitHub/newsletter-assistant
git add CLAUDE.md CHANGELOG.md
git commit -m "$(cat <<'EOF'
Reframe project around personal-knowledge-OS concept in CLAUDE.md

Replaces the 5-line Project Overview ("personal knowledge assistant
built in two phases") with the validated "personal knowledge OS, two
compounding exit ramps" framing — apply (research panel + codebase)
and retain (wiki + notes + vector). Adds a "Where we are on the
journey" section that's honest about consume + Q&A working today vs.
thinking-partner depth + recall + research-panel-as-habit being
aspirational, and a 4-point decision rubric for evaluating future
work.

Same framing being applied in companion repo knowledge-pipeline as a
separate PR.

Spec: docs/superpowers/specs/2026-05-11-personal-knowledge-os-framing-design.md

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
EOF
)"
```

- [ ] **Step 2: Confirm commit succeeded**

Run: `git log -1 --oneline`

Expected: shows the new commit on `project-framing-reorientation`.

### Task A6: Push and open PR

- [ ] **Step 1: Re-check PR #259 state before pushing**

Run: `gh pr view 259 --json state,mergedAt`

If `state=MERGED` and Task A2-bis was NOT executed, STOP. Add Task A2-bis as an additional commit before pushing (the framing replacement on its own will leave the now-orphan `### Two user jobs` subsection in place).

If `state=OPEN`, proceed.

- [ ] **Step 2: Push branch**

Run: `git push origin project-framing-reorientation`

Expected: branch already exists on origin (pushed earlier when spec was committed); this push adds the new commit.

- [ ] **Step 3: Open PR**

Run:
```bash
gh pr create --title "Reframe project around personal-knowledge-OS concept" --body "$(cat <<'EOF'
## Summary

Replaces the 5-line \`Project Overview\` in \`CLAUDE.md\` with the validated "personal knowledge OS, voice-first, two compounding exit ramps" framing. Adds a "Where we are on the journey" section honest about what works today vs. aspirational, and a 4-point decision rubric for evaluating future work.

Same framing being applied to companion repo \`knowledge-pipeline\` in a separate PR.

## Why now

The project's mental model has shifted from "voice AI for newsletters" (the v0.1 framing still in CLAUDE.md) to "personal knowledge OS" (consumption + thinking + retention + retrieval, with optional detour into applied work via the research panel). The CLAUDE.md framing should reflect that so every future Claude session, every PR review, and every "should I build this?" decision starts from the same orienting context.

## Validation

Framing was developed via the \`superpowers:brainstorming\` skill and validated through several rounds of refinement. The full spec lives at \`docs/superpowers/specs/2026-05-11-personal-knowledge-os-framing-design.md\` (committed earlier on this branch).

The framing's own decision rubric (Section 4) was applied to this very change as a self-test — passes 3/4 (rubric item 4 is N/A for a doc change).

## Test plan

- [x] Markdown renders cleanly (4 new sections, no stray markers)
- [x] All other CLAUDE.md content (OpenWolf header, Documentation conventions, Git Workflow, Architecture tree, etc.) unchanged
- [x] CHANGELOG entry added under \`[Unreleased]\` \`### Changed\`
- [ ] After merge: rebase PR #259 (\`main-agent-richer-extraction-followup\`) and drop its now-redundant \`### Two user jobs\` subsection (the new framing supersedes it)

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

- [ ] **Step 4: Capture the PR URL**

The output of \`gh pr create\` returns the PR URL. Note it — needed for cross-referencing in PR B's body.

---

## PR B — knowledge-pipeline

**Branch:** new branch `project-framing-reorientation` on the sibling repo.

### Task B1: Switch repos and create branch

- [ ] **Step 1: cd into knowledge-pipeline**

Run: `cd /Users/cyyang/GitHub/knowledge-pipeline`

- [ ] **Step 2: Sync main and branch off**

Run:
```bash
git checkout main
git pull
git checkout -b project-framing-reorientation
```

Expected: clean branch, no uncommitted changes.

### Task B2: Replace the Project Overview in CLAUDE.md

**Files:**
- Modify: `/Users/cyyang/GitHub/knowledge-pipeline/CLAUDE.md` (replace lines 5–7)

- [ ] **Step 1: Verify the section to replace is the current one-line Project Overview**

Run: `sed -n '5,7p' CLAUDE.md`

Expected:
```
## Project Overview

Dagster-orchestrated knowledge pipeline; companion to `newsletter-assistant`. See [`CHANGELOG.md`](CHANGELOG.md) for release history.
```

If the output is different, STOP and inspect — KP may have changed since the spec was written.

- [ ] **Step 2: Replace the block using the Edit tool**

`old_string`:
```
## Project Overview

Dagster-orchestrated knowledge pipeline; companion to `newsletter-assistant`. See [`CHANGELOG.md`](CHANGELOG.md) for release history.
```

`new_string`:
````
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

See [`CHANGELOG.md`](CHANGELOG.md) for release history.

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
````

- [ ] **Step 3: Verify the edit landed cleanly**

Run: `grep -n '## Project Overview\|## How compounding\|## Where we are\|## Decision rubric\|## Git Workflow' CLAUDE.md`

Expected: 5 lines of output, headings in order: Project Overview, How compounding, Where we are, Decision rubric, Git Workflow. Git Workflow (and everything below) is the next existing section — confirms we didn't accidentally delete anything.

### Task B3: Add CHANGELOG entry

**Files:**
- Modify: `/Users/cyyang/GitHub/knowledge-pipeline/CHANGELOG.md` (add bullet under `[Unreleased]`)

- [ ] **Step 1: Verify the [Unreleased] section's current state**

Run: `head -15 CHANGELOG.md`

Note whether `[Unreleased]` already has entries. The new bullet goes under `### Changed` (create the subsection if it doesn't exist).

- [ ] **Step 2: Use the Edit tool to add the bullet**

If `[Unreleased]` is empty (only contains the section header followed by `---`):

`old_string`:
```
## [Unreleased]

---
```

`new_string`:
```
## [Unreleased]

### Changed

- **Project framing in `CLAUDE.md` reoriented around the personal-knowledge-OS concept with two compounding exit ramps** — apply (research panel + codebase, owned by `newsletter-assistant`) and retain (wiki + indexing + retrieval, owned by this repo). Adds a "Where we are on the journey" section honest about what works today (backups + wiki synthesis) vs. WIP (index pipeline + evals) vs. aspirational (cross-corpus retrieval ranking, wiki-to-voice-agent bridge), plus a 4-point decision rubric for evaluating future work. Same framing applied in companion repo `newsletter-assistant`.

---
```

If `[Unreleased]` already contains entries, insert the new `### Changed` block (or extend an existing one) appropriately — don't overwrite.

- [ ] **Step 3: Verify**

Run: `head -15 CHANGELOG.md`

Expected: `[Unreleased]` section now contains the new `### Changed` bullet, followed by `---` and the next version section.

### Task B4: Local rendered-markdown sanity check

- [ ] **Step 1: Open CLAUDE.md in a markdown viewer of choice**

Visually confirm:
- All 4 new sections appear in order
- Bold/italic markers render correctly
- Bullet lists render properly
- Existing sections below ("Git Workflow" onwards) untouched

### Task B5: Commit on KP's branch

**Files staged:** `CLAUDE.md`, `CHANGELOG.md`

- [ ] **Step 1: Stage and commit**

Run:
```bash
cd /Users/cyyang/GitHub/knowledge-pipeline
git add CLAUDE.md CHANGELOG.md
git commit -m "$(cat <<'EOF'
Reframe project around personal-knowledge-OS concept in CLAUDE.md

Replaces the one-line Project Overview ("Dagster-orchestrated knowledge
pipeline; companion to newsletter-assistant") with the validated
"personal knowledge OS, two compounding exit ramps" framing — same
shape as the companion change in newsletter-assistant.

Sections 1, 2, 4 share text with newsletter-assistant (the universal
framing). Section 3 (trajectory) is KP-specific: backups + wiki
synthesis work today; index pipeline + evals are WIP; wiki-to-voice
bridge is THE highest-leverage open piece; cross-corpus retrieval is
aspirational. Section 4 item 4 is "personal-corpus-of-one shape" (KP
has no voice surface, so the newsletter-assistant rubric's
"voice-shaped" item doesn't apply).

Spec lives at newsletter-assistant repo:
docs/superpowers/specs/2026-05-11-personal-knowledge-os-framing-design.md

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>
EOF
)"
```

### Task B6: Push and open KP PR

- [ ] **Step 1: Push branch**

Run: `git push -u origin project-framing-reorientation`

- [ ] **Step 2: Open PR**

Use the URL captured from PR A in Task A6 Step 4. Replace `<PR_A_URL>` below with that value.

Run:
```bash
gh pr create --title "Reframe project around personal-knowledge-OS concept" --body "$(cat <<'EOF'
## Summary

Replaces the one-line \`Project Overview\` in \`CLAUDE.md\` with the validated "personal knowledge OS, two compounding exit ramps" framing — same shape as the companion change in \`newsletter-assistant\`.

Sections 1, 2, 4 share text with newsletter-assistant (the universal framing). Section 3 (trajectory) is KP-specific: backups + wiki synthesis work today; index pipeline + evals are WIP; wiki-to-voice bridge is THE highest-leverage open piece; cross-corpus retrieval is aspirational. Section 4 item 4 is "personal-corpus-of-one shape" (KP has no voice surface).

## Why now

The mental model of the two-project system has clarified: \`newsletter-assistant\` is the real-time agent layer; this repo (\`knowledge-pipeline\`) is the async ingestion + synthesis + retrieval infra layer. Both should ground future decisions in the same vision so the system evolves coherently across repos.

Companion PR in newsletter-assistant: <PR_A_URL>

## Validation

Framing was developed via the \`superpowers:brainstorming\` skill on the newsletter-assistant repo and refined for KP's specifics (Section 3 trajectory + Section 4 item 4). Full spec lives at \`docs/superpowers/specs/2026-05-11-personal-knowledge-os-framing-design.md\` in newsletter-assistant.

## Test plan

- [x] Markdown renders cleanly (4 new sections, no stray markers)
- [x] All other CLAUDE.md content (Git Workflow, Package Manager, Common Commands, DAG Versioning, Architecture, etc.) unchanged
- [x] CHANGELOG entry added under \`[Unreleased]\` \`### Changed\`

🤖 Generated with [Claude Code](https://claude.com/claude-code)
EOF
)"
```

- [ ] **Step 3: Cross-link PRs**

Edit PR A's body (the newsletter-assistant PR) to add a "Companion PR in knowledge-pipeline: <PR_B_URL>" line near the top, similar to how PR B references PR A.

Run: `gh pr edit <PR_A_NUMBER> --body "$(...)"` with the updated body, OR edit via the GitHub web UI.

---

## Post-merge cleanup

- [ ] **After PR A merges:** Rebase PR #259 (`main-agent-richer-extraction-followup`) against main. The rebase will surface the conflict between PR #259's `### Two user jobs` block and the new framing. Resolve by deleting PR #259's `### Two user jobs` subsection (it's superseded).

```bash
cd /Users/cyyang/GitHub/newsletter-assistant
git checkout main-agent-richer-extraction-followup
git fetch origin main
git rebase origin/main
# Resolve conflicts in CLAUDE.md by deleting the `### Two user jobs` block
git add CLAUDE.md
git rebase --continue
git push --force-with-lease origin main-agent-richer-extraction-followup
```

- [ ] **After both PR A and PR B merge:** Update memory at `~/.claude/projects/-Users-cyyang-GitHub-newsletter-assistant/memory/` with a project memory pointing at the new framing — so future sessions across both repos start from the same orienting concept.

---

## Self-review checklist

- [x] **Spec coverage:** Both CLAUDE.md replacements covered (Tasks A1-A2 and B2). CHANGELOG entries covered (A3, B3). Out-of-scope items respected (no other doc updates, no refactor work, no shared canonical doc).
- [x] **No placeholders:** Every Edit tool usage has explicit `old_string` and `new_string` content. Every command has expected output. PR-creation HEREDOCs are complete.
- [x] **Type/string consistency:** Both PRs use the same commit message subject pattern; both PR titles match. Section heading order is identical across both files (Project Overview → How compounding → Where we are → Decision rubric).
- [x] **Path 1 vs Path 2 handled:** Task A2-bis covers the case where PR #259 merges before this work starts. Task A6 Step 1 has a re-check guard before pushing.
- [x] **Sequencing explicit:** PR A first, PR B second, both can be reviewed independently. Cross-link added in Task B6 Step 3.
- [x] **Verification per PR:** Markdown render check (A4, B4), grep-based section verification (A1 Step 3, B2 Step 3), CHANGELOG presence check (A3 Step 3, B3 Step 3).
