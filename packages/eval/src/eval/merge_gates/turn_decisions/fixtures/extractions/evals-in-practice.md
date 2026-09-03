---
content_id: kp_queue::evals-in-practice
title: Using evals in practice
source: knowledge-pipeline queue.db extraction_calls id=151, prompt_label narrative_v3
captured: 2026-09-03
---
Speakers and author:
Ara Khan Cline (speaker, works at Cline), the host (unnamed)

Structure:
a sequence - the talk presents three stages for using evals and a set of heuristics and engineering practices for building and improving evals for coding agents

Core idea:
Evals are imperfect and often misinterpreted, but used correctly they help improve agents: follow practical heuristics, treat evals as both engineering and philosophy problems, and iteratively build/run targeted benchmarks (including creating your own) to hill-climb agent performance.

Load bearing claims (19):
1. Most people are wrong about evals; two common wrong camps are (1) the objective-metrics camp that overtrusts dashboard numbers and (2) the taste camp that dismisses metrics in favor of subjective vibes — the truth lies between these extremes. Anchor: speaker's explicit two-camp critique.
2. When models or companies publish single-number scores (model app eval numbers), those numbers are approximations and should not be taken at face value; they can be misleading about real-world behavior. Anchor: repeated admonition "just don't believe them" and reference to a critical tweet about Meta benchmark maxing.
3. Heuristic: stay current but don't be the earliest adopter — wait a few weeks for a release to 'settle' before switching models, because the frontier changes every few months and preferences shift rapidly. Anchor: recommendation to let a new model "sit on fire for a couple weeks".
4. Heuristic: look for very new and very precise evals because many standard benchmarks have become outdated and no longer measure frontier capabilities (example: OpenAI said a bench no longer measures frontier coding). Anchor: reference to OpenAI blog post noting a bench no longer measures frontier coding capabilities.
5. Three-stage progression for using evals: (1) leverage others' evals, (2) use evals to improve your own agents, (3) build custom evals for specific use cases — the talk focuses on stages 1 and 2. Anchor: speaker's staged roadmap.
6. Building useful evals for coding agents is much harder than single-shot LM benchmarks because agents act in environments, manipulate files, run tests and have wide search spaces; single-turn binary-answer tasks don't capture that complexity. Anchor: contrast between single-turn QA (e.g., "how many toes does a cat have") and multi-step agent tasks.
7. Client (the speaker's company) collected real user coding sessions (with opt-in and paid participants) to design benchmarks that reflect real-world programming problems; this required heavy manual data cleaning and curation. Anchor: description of Client's data collection and cleaning process.
8. TerminalBench (from Stanford) provides ~89 terminal-based coding tasks that approximate real-world infra/programming problems (race conditions, DB issues), designed to run with CLI-based coding agents and take minutes to tens of minutes per task. Anchor: named TerminalBench and count of 89 tasks and examples.
9. An eval run should execute in isolated environments (VMs/containers) containing the repo and setup; infrastructure tools like Harbor (from Loda Institute) let you parallelize runs across tasks so the slowest task is the limiting factor. Anchor: named tools Harbor, Daytona, Docker, Model; concept that slowest task limits throughput.
10. Evaluation must inspect failure traces (all LM calls and agent actions) to allocate failure causes into categories (e.g., harness bug, retry-tool broken, model failure) so you can pull a few levers that yield large gains. Anchor: description of running another agent to analyze traces and allocate failures.
11. When benchmarking agents you test three things: (1) the model, (2) the harness/integration, and (3) the task design (if tasks are trivial, high scores mean nothing). Anchor: explicit three-way testing claim and example that Anthropic models may perform differently across harnesses like Cloud Code.
12. Client's initial internal score on their coding eval was 43%; by fixing infrastructure (CPU, memory), timeouts and prompting/thinking behavior they improved scores. Anchor: cited starting score of 43% and examples of levers changed (CPU, memory, timeouts, prompting).
13. There are three zones of improvement after an initial eval: Zone 1 fixes (obvious harness bugs and infrastructure issues), Zone 2 nuance improvements (prompting and model-family-specific tweaks), Zone 3 danger (overfitting/cheating to raise benchmark scores). Anchor: explicit zone taxonomy and warning about overfitting/cheating.
14. Some prompt-engineering changes (like asking the model to 'think more') can help sometimes but can also hurt by causing the model to loop or produce long unhelpful outputs (examples: model getting stuck in 2000-token loops). Anchor: anecdote about 'think more' sometimes causing the model to 'go in circles' for ~2000 tokens.
15. Hill-climb on a benchmark: get a score, analyze failures, improve harness/prompts/infrastructure, and repeat; do both objective scoring and subjective 'vibe' checks (does it feel good to use). Anchor: repeated advice to 'hill climb' and to pass both the vibe check and maintain a decent score.
16. Supporting additional model families (e.g., Anthropic vs Gemini) can expand user coverage because different model families behave differently under the same harness; hill-climbing per-model-family is necessary. Anchor: observation that Client was better on Anthropic models than Gemini and that supporting other models gained users.
17. Practical tooling and compute choices matter: you can run tasks locally with Docker if you have the compute, or use hosted infra like Model; Harbor helps split tasks and run in parallel to speed evaluation. Anchor: named options Docker, Model, Harbor and tradeoff comment.
18. Terminal-style agent evals can take 30–40 minutes for some tasks, which indicates they exercise complex agent behaviors and thus are more realistic than trivial benchmarks. Anchor: reported per-task durations of up to 30–40 minutes.
19. If no good public eval exists for your use case, build one tailored to real user data and run it as an evaluation suite rather than ignoring evals entirely — even though many people dismiss evals, building your own is valuable. Anchor: Client's decision to build evals after concluding public ones were inadequate.

Delivery beats (5):
1. Evals are commonly misunderstood: people either overtrust dashboard numbers or dismiss metrics as 'vibes' — the talk frames two wrong camps to set up how to use evals properly.
Anchor: speaker's two-camp critique (objective-metrics vs taste camp)
bridge_to: why published single-number scores are unreliable
2. Published single-number model scores are approximations and often misleading for real-world behavior, so don't take them at face value.
Anchor: admonition "just don't believe" model app eval numbers and reference to a tweet critiquing Meta's benchmark maxing
bridge_to: heuristics for when to adopt new models
3. Heuristics: stay current but wait a few weeks before switching to a new frontier model, and prefer new, precise evals because many standard benchmarks are outdated (OpenAI acknowledged a bench no longer measures frontier coding).
Anchor: "let it sit on fire for a couple weeks" and OpenAI blog example
bridge_to: the three-stage roadmap for using evals
4. Three stages to use evals: (1) leverage others' evals, (2) use evals to improve your agents, (3) build custom evals — the speaker focuses on stages 1 and 2 and urges teams to run and hill-climb benchmarks.
Anchor: explicit staged roadmap from the talk and emphasis on hill-climbing
bridge_to: why coding-agent evals are harder than single-shot LM evals
5. Coding-agent evals are harder because agents act in environments (read files, run commands, run tests); use terminal-style suites like TerminalBench (89 tasks) and infrastructure tools (Harbor, Model) to run isolated environment runs and analyze traces.
Anchor: TerminalBench = 89 tasks, Harbor and Model named tools and VM/container isolation

Named concepts and entities:
Ara Khan Cline, Client (company), TerminalBench, Harbor (Loda Institute), Model (infrastructure), Daytona, Docker, Anthropic, Gemini, Codex, CPU/memory/timeouts (infrastructure levers), hill-climbing, three-zone improvement taxonomy (Zone 1/2/3)
