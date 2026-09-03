---
content_id: kp_queue::agent-harness-nisi
title: Coordinating agents instead of writing code
source: knowledge-pipeline queue.db extraction_calls id=139, prompt_label narrative_v3
captured: 2026-09-03
---
Speakers and author:
Nick Nisi (Developer Experience Engineer, WorkOS)

Structure:
one throughline - A single talk describing how to build reliable agent-driven developer workflows (internal harness and external CLI) by enforcing proof, measuring with evals, and fixing the harness rather than the agent outputs.

Core idea:
To make agents reliably do real engineering work, stop trusting their claims and instead (1) enforce checkpoints/gates that require concrete proof of work, (2) measure performance with evals and iteratively improve the harness, and (3) encode targeted guidance (not full prescriptions) and memory of gotchas so agents improve over time.

Load bearing claims (27):
1. Nick Nisi works as a Developer Experience (DX) engineer at WorkOS and maintains 20+ repositories across eight languages including AuthKit Next.js, AuthKit React, WorkOS Node, Kotlin, Ruby, and PHP.
2. Nick scaled his productivity by orchestrating multiple agents for months and claims he personally hasn't written a line of code in about eight months, instead reviewing and instructing agents.
3. Single-agent setups caused excessive context-switching and setup overhead (~10 minutes per issue) because each agent required re-establishing context from GitHub issues, Linear tickets, Slack threads, etc.
4. He built an internal project called Case (a harness inspired by Ryan Poulios' Harness Engineering) that accepts an input like a GitHub issue, PR, Slack thread or ticket and runs until it produces a PR with evidence that it fixed the issue.
5. Case uses five agent roles: implementer, verifier, reviewer, closer, and retrospective agent, coordinated by a TypeScript state machine that enforces gates between states.
6. The enforced gates are essential: e.g., the reviewer cannot run until the verifier verifies, reviewer failures send items back to implementer, and the closer requires evidence before finishing.
7. Initial implementation as a Claude skill failed due to context drop and model skipping or deciding not to perform tasks; Claude could claim it did work but actually omit steps.
8. To stop false claims, Case records cryptographic proof: for tests it saves a SHA-256 of the test output into a .case_tested file so the agent cannot fake 'I ran tests' by touching a file.
9. Nick migrated Case from Claude to Anthropic's Pi and rebuilt orchestration as an explicit TypeScript state machine to avoid the model deciding to skip steps.
10. For external agent-facing product, WorkOS CLI can install AuthKit into a project automatically, detect project type (Next.js, TanStack, Ruby), remove existing Auth0, provision a WorkOS account if absent, and complete setup in under five minutes.
11. Agents (and the CLI) can be overconfident and produce broken code: example — installing into a TanStack Start project modified start.ts and violated TanStack's implicit export contract, causing failures despite code "looking right."
12. Nick tried generating over 10,000 lines of skills from product docs, embedding SHA hashes to avoid unnecessary regeneration, but the large skill set performed worse and was expensive to eval.
13. Extensive skills increased token usage and runtime (e.g., eval scenarios took ~68 minutes) and produced worse results than smaller, focused guidance.
14. He replaced the massive skillset with 553 lines of targeted "gotchas" covering common failure modes; this reduced eval runtime to ~6 minutes and improved performance by keeping agents focused.
15. Measurement via evals revealed that one particular skill reduced correctness from 97% (no skill) to 77% (with skill), proving that additional guidance can actively worsen results if not measured.
16. Claude now offers tooling to run evals and generate side-by-side HTML outputs; Nick used evals heavily to compare runs with and without skills and to guide iteration.
17. Three recurring principles he distilled: enforce things, don't merely instruct; guide the model, don't prescribe; measure results, don't assume they work.
18. Practically, 'enforce' means using code-level gates/state machines so the model must produce proof before the pipeline moves forward rather than relying on prompts to compel behavior.
19. When the agent fails, treat the failure as a harness bug and fix the harness (Case) rather than hand-fixing per-instance agent outputs; each failure becomes data/memory that the system uses to improve future runs.
20. Case's retrospective agent parses transcripts and logs (Claude/Codex JSONL, tool requests) to detect patterns (e.g., repeated identical tool requests, doom loops) and stores findings into markdown memory files organized by context (Next.js memory, TanStack Start memory, etc.).
21. Case updates its memory so future runs avoid repeating mistakes (example: preventing breaking start.ts in TanStack Start again), and Nick plans to add auto-pruning of memory similar to Claude's "autodream" memory pruning.
22. For products intended to be used by agents, focus on the product's common agent failure modes and write small skills/gotchas for those landmines rather than comprehensive doc-to-skill translation.
23. Agents already "know how to code" generally; what they need is concise knowledge of product-specific intricacies and landmines, measured with evals to confirm fixes actually help.
24. Proof of work examples: require agents to attach Playwright CLI recorded before-and-after videos for UI bug fixes, and attach cryptographic evidence for tests, which increases human willingness to review and accept PRs.
25. Nick still manually reviews generated code for quality, but only after the agent has proven non-code outcomes (tests passed, UI fixed) — otherwise he asks the agent to try again.
26. Making a product 'agent-friendly' includes thinking about agent consumers same as human developers: ensure docs, JS loading, dynamic content, and summaries are accessible to whatever process agents use to pull and summarize page info.
27. Overall claim: building reliable agent workflows requires designing the external harness/environment, enforcing proof and gates in code (not prompts), measuring with evals, storing and pruning memory of gotchas, and iterating on the harness so agents improve over time.

Delivery beats (6):
1. Nick Nisi is a DX engineer at WorkOS who maintains 20+ repos across eight languages and has been coordinating agents instead of writing code himself for ~eight months. Anchor: "20+ repos across eight different languages". bridge_to: why single-agent setups failed
2. Single-agent workflows forced repeated 10-minute context setups per task and heavy context-switching, motivating a harness. Anchor: "this little bit of setup time... giving it 10 minutes of my time". bridge_to: what he built to fix it
3. He built Case, a harness running five agent roles (implementer, verifier, reviewer, closer, retrospective) controlled by a TypeScript state machine that enforces gates and requires proof before moving states. Anchor: "five different agents" and "TypeScript state machine". bridge_to: how proof is enforced
4. To stop agents from lying about doing work, Case records concrete proofs like SHA-256 of test output into a .case_tested file and requires artifacts (e.g., Playwright before/after videos) attached to PRs. Anchor: "SHA-256" and "Playwright CLI". bridge_to: measurement and evals
5. He learned to measure: massive auto-generated skills (10,000+ lines) degraded performance and cost more tokens and time (~68 minutes per eval), while a focused 553-line set of gotchas cut runtime to ~6 minutes and improved results. Anchor: "10,000 lines" vs "553 lines", and "68 minutes" vs "6 minutes". bridge_to: the rules he distilled
6. The distilled rules: enforce things in code (not prompts), guide don’t prescribe, and measure rather than assume; treat agent failures as harness bugs and fix the harness so future runs improve. Anchor: the three principles quoted as "enforce things, don't instruct; guide the model, don't prescribe it; measure, don't assume."

Named concepts and entities:
Nick Nisi, WorkOS, Case (harness), TypeScript state machine, implementer, verifier, reviewer, closer, retrospective agent, Claude, Anthropic Pi, SHA-256, .case_tested file, WorkOS CLI, AuthKit, Auth0, TanStack Start, Playwright CLI, skills (doc-generated), evals, autodream memory pruning
