---
content_id: kp_queue::sota-benchmarking
title: There is no single state-of-the-art model
source: knowledge-pipeline queue.db extraction_calls id=145, prompt_label narrative_v3
captured: 2026-09-03
---
Speakers and author:
not named in the source

Structure:
one throughline - a single talk arguing that 'state of the art' for generative image/video models is multi-dimensional and that benchmarking must combine task-specific quality, larger sample human evaluation, and efficiency (compute/latency/cost) to choose the right model.

Core idea:
There is no single state-of-the-art model; instead multiple models sit on different Pareto fronts tradeoffing quality and efficiency, so properly answering 'which model is SOTA' requires: (1) target-use-case metrics, (2) large and task-matching human evaluations, (3) multiple leaderboards/metrics, and (4) measuring efficiency (latency, cost, energy) alongside quality.

Load bearing claims (17):
1. People commonly use two naive methods to pick state-of-the-art models: checking public leaderboards and running internal evaluations; both often lead to defaulting to large foundation models.
2. Different public leaderboards produce different rankings for the same family of image-editing models: Arena/Design Arena/Artificial Analysis disagree on top models and relative placements (example: model 'Human' ranks 10 on Artificial Analysis and 5 on Arena).
3. Leaderboard Elo/quality score scales differ across leaderboards (examples: some use ranges ~1100-1300, others use different ranges), so relative model strengths are not consistent between leaderboards.
4. Leaderboards aggregate many tasks; per-use-case performance varies — e.g., models that top overall leaderboards are often not top for specific tasks like object removal or text editing.
5. When you focus on a specific subtask (e.g., text rendering), using a leaderboard or metric targeted to that task produces a more consistent ranking and larger score separations between models (example: text-rendering metrics yield clearer first/second placements).
6. Public leaderboards are often statistically small for production: example leaderboards built from a few thousand samples, while production services can generate millions of inferences per day, so leaderboard sample size can be insufficient.
7. Win-rate distributions in pairwise human battles show even top models lose a substantial fraction of battles (often ~40% loss), so small-sample evaluations risk choosing a model that will fail for many real users.
8. Internal manual inspection is common (trying a few prompts, eyeballing outputs) but is heavily biased by the inspector's preferences and by the small number of samples inspected.
9. Automated metrics like CLIP score vary little between models on some datasets and can produce inconsistent rankings across datasets; relying on a single metric is misleading.
10. Choosing metrics that match the use case (for example, text-rendering-specific metrics) increases ranking consistency and effect size between models.
11. Quality is often driven by compute: large models used in leaderboards can require far greater compute for evaluation. Example: generating 26K images at ~62 seconds per image took ~20 days of compute, cost ~$5,000 and consumed ~556 kWh (claimed), equivalent to ~400 marathons worth of runner energy.
12. Efficient models can dramatically cut evaluation time and cost: example efficient model produced same-size evaluation in ~7 hours, cost $265, and energy equivalent to ~4 marathons, because its per-image generation latency is under 1 second versus 62 seconds.
13. Because of quality/compute tradeoffs, Pareto plots (quality on y-axis, efficiency metric like latency or price on x-axis) show multiple Pareto-front models rather than one single SOTA; several models can be on the Pareto front depending on the metric.
14. Optimizing for a specific task (e.g., text rendering) moves the Pareto front: models compressed/optimized for that task (examples: Flux 2 family, BFL collaboration mentioned) can outperform general models on the task while being much faster.
15. Practical compression and efficiency techniques used: per-module adaptive quantization, pruning of unimportant components, reducing diffusion denoising steps via distillation or caching (e.g., lowering steps from 20-50 to as low as 4 depending on aggressiveness), and advanced caching methods.
16. Good evaluation practice (recommended takeaways): evaluate on many samples, match evaluation conditions to user/use-case, use multiple metrics (and understand what each measures), and include efficiency metrics (latency, cost, energy) when selecting models.
17. The speaker's team (Puna) builds 'performance models' served behind endpoints: they claim to have some of the fastest image and video models running in 1-5 seconds and contribute open-source packages and resources for compression and efficiency research.

Delivery beats (6):
1. Benchmarking by public leaderboards looks convenient but is inconsistent: different leaderboards (Arena, Design Arena, Artificial Analysis) rank the same image-editing models differently and use different Elo/score ranges.  
Anchor: example 'Human' model ranks 10 on Artificial Analysis and 5 on Arena; Elo ranges reported ~1100-1300 vs other ranges.  
bridge_to: why per-task and sample-size matter
2. Per-task leaderboards and targeted metrics change who looks best: focusing on a single subtask like text rendering yields a different, more stable ranking and larger score gaps between models.  
Anchor: text-rendering-specific metrics produced consistent first/second placements (Flux variants and others cited).  
bridge_to: why small sample sizes and win rates are unreliable
3. Many public evaluations are small relative to production and win rates show top models still lose often: leaderboards often use a few thousand samples while production sees millions of inferences; pairwise win rates show top models lose ~40% of battles.  
Anchor: leaderboards built on 'a few thousand' samples; win rates implying ~40% losses for models.  
bridge_to: internal evaluation pitfalls
4. Internal evaluation via manual inspection is heavily biased by reviewers and the small sample of prompts seen; automated metrics like CLIP can also be unhelpful because score differences are tiny and rankings change across datasets.  
Anchor: human preference flips across example images; CLIP scores showed small variations and inconsistent rankings across datasets.  
bridge_to: include efficiency in decisions
5. Compute/efficiency matters: large 'SOTA' models can be hugely expensive to evaluate while efficient models give similar or acceptable quality at far lower latency, cost, and energy — illustrated by a 26K-image eval costing ~$5,000 and taking 20 days vs an efficient eval costing $265 and taking 7 hours.  
Anchor: 26K images at ~62s each → ~20 days compute, $5,000 cost, ~556 kWh; efficient model did same eval in 7 hours for $265 (~4 marathon-energy).  
bridge_to: how to pick models in practice
6. Use Pareto plots and task-targeted metrics to pick models: draw quality vs latency/cost, find the Pareto front for your specific use case, and prefer compressed 'performance models' or targeted optimizations (quantization, pruning, denoiser-step reduction, caching/distillation) to reach usable tradeoffs.  
Anchor: recommended techniques—per-module quantization, pruning, reducing steps by distillation/caching to as few as 4, and example 'performance models' running 1–5s at Puna.

Named concepts and entities:
Arena, Design Arena, Artificial Analysis, ChatGPT Image, CLIP score, Pareto plots, Flux 2, BFL, Puna, per-module quantization, pruning, denoiser step reduction, distillation, caching, performance models
