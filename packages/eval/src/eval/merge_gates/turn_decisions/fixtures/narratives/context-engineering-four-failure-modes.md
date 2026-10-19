---
content_id: kp_queue::3fdd130d-6131-8017-943d-fda68e7da90b
title: "Context Engineering for AI Agents: 4 Failure Modes"
source: sessions.db tool_calls id=1587, session newsletter-553a2e0878ae, 2026-10-19T09:00:47Z (the narrative_v3 tool result production sent the model)
captured: 2026-10-19
note: |
  One throughline over a set of four failure modes (poisoning, distraction,
  confusion, clash), each with one fix. Each mode has its own beat and its own
  specific (the retry-driver note, the repeated history, 46 vs 19 tools, the
  old note beside its correction), which lets a probe tell one member from
  several by stems alone.
---
Speakers and author:
the host (unnamed in source)

Structure:
one throughline - a single explanatory talk that defines four failure modes of large-agent context windows and proposes one compacting/curation fix for each

Core idea:
As context windows grow, agents degrade due to four failure modes — poisoning, distraction, confusion, and clash — and each should be fixed by deliberately removing or validating parts of the context (validate, compact, curate, prune) so the agent holds less but more useful context.

Load bearing claims (16):
1. Context windows have grown from a few thousand tokens to around a million or more (scale change anchor).
2. Larger context windows let agents store more instructions, tool results, docs, message history and tool outputs; initial parts typically include system prompt and task prompt (agent context composition anchor).
3. A model does not 'look up' context like a database row; attention is spread across tokens and the attention budget is finite, so more tokens compete for limited attention (attention budget anchor).
4. A recent study of 18 frontier models found they became less reliable as context window size increased, a phenomenon named 'context rot' (18-model study, context rot anchor).
5. Failure mode 1 — context poisoning — occurs when the agent writes an incorrect conclusion into context (the example: an incorrect agent note that the new DB driver retries automatically) and then treats it as fact (poisoning example anchor).
6. Poisoned context causes downstream harmful actions: file deletions of valid retry code in the migration example (consequence anchor).
7. Fix for poisoning is validation: check conclusions against real tests (e.g., a connection test would have prevented the bad 'no-retry' note) before writing them into persistent context (validation fix anchor).
8. Failure mode 2 — context distraction — happens when a long message history becomes the strongest pattern and the model repeats past actions instead of solving the current job (distraction pattern anchor).
9. Fix for distraction is compaction: summarize long histories and replace full logs with lossy summaries, and move detailed records to external permanent files to be fetched only when needed (compaction fix anchor).
10. Compaction is lossy and summaries-of-summaries can drift, so prefer storing detailed info outside the window and pulling it in when necessary (compaction caveat anchor).
11. Failure mode 3 — context confusion — comes from tool sprawl: many tool definitions in the window make choosing the right tool harder (tool sprawl anchor).
12. A benchmark showed a model failed a task with 46 tools available but passed it with only 19 tools, demonstrating tool-count matters (benchmark: 46 vs 19 tools anchor).
13. Fix for confusion is curation: give the agent only the handful of tools needed for the job and let it fetch others on demand (curation fix anchor).
14. Failure mode 4 — context clash — arises when conflicting information accumulates in the window (example: an old incorrect note and a later correction both present) (clash example anchor).
15. Clash leads to contradictory signals inside the window and can confuse the agent about the current state (contradiction consequence anchor).
16. Fix for clash is pruning: delete superseded information or start a fresh context that restates the corrected current state, leaving poisoned material behind (pruning fix anchor).

Delivery beats (6):
1. The talk opens by describing how context windows have grown dramatically (from thousands to ~1,000,000+ tokens) and what typically fills them: system prompt, task prompt, project docs, tool definitions, message history, and tool results; these initial descriptions set up why scale matters. [Anchor: ~1,000,000+ tokens] [From claims: 1, 2]
2. It explains a core mechanism: models don't perform database-like lookups; every token competes for a finite attention budget, so more context can dilute useful signals — this is the reason bigger windows can harm performance. [Anchor: 'attention budget'] [From claims: 3, 4]
3. Failure mode 1 (context poisoning) is introduced with the migration example: the agent misreads driver docs, writes a false note that retries are automatic, and then deletes valid retry code; the recommended fix is to validate conclusions (e.g., run a connection test) before persisting them. [Anchor: incorrect agent note about retries] [From claims: 5, 6, 7]
4. Failure mode 2 (context distraction) is that long histories become the dominant pattern and agents repeat past actions instead of solving the next step; the fix is compaction — summarize or move details into permanent files and only fetch when needed — while noting summaries are lossy and can drift. [Anchor: 'summarize' compaction] [From claims: 8, 9, 10]
5. Failure mode 3 (context confusion) comes from tool sprawl making tool selection harder; a benchmark showed failure with 46 tools but success with 19, so the fix is curation: supply only the handful of tools the job needs and fetch others on demand. [Anchor: benchmark 46 vs 19 tools] [From claims: 11, 12, 13]
6. Failure mode 4 (context clash) occurs when conflicting versions of information (old poisoned notes and later corrections) coexist; this confuses the agent, and the fix is pruning: delete superseded info or restart a fresh window that states the corrected current state. [Anchor: old note vs later correction example] [From claims: 14, 15, 16]

Named concepts and entities:
context rot, context poisoning, context distraction, context confusion, context clash, validate, compact (compaction), curate, prune
