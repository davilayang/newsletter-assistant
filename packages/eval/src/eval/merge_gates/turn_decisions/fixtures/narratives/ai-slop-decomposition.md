---
content_id: kp_queue::3aed130d-6131-8063-bd68-fc78bcf3c188
title: Tais Castello Branco — Ending AI Slop by Decomposing Subjective Domains
source: knowledge-pipeline queue.db extraction_calls id=1325, prompt_label narrative_v3
captured: 2026-09-09
note: item 2 of the captured listing `kp_queue_more_available`, so a probe can
  script a listing and a fetch of one of its items with matching ids
---
Speakers and author:
Tais Castello Branco (founder, Taste Labs), presentation on AI slop; host not named in the source

Structure:
one throughline - a single argument that subjective domains produce 'AI slop' because they are hard to measure, and that solving slop requires decomposing subjective tasks into verifiable components, routing problems to the right methods, and improving data quality and evaluation

Core idea:
Subjective domains (design, creative writing, personality) cause 'AI slop' because capability follows measurability and models collapse to the mean; to fix this, break fuzzy problems into verifiable components, choose the correct training/evaluation method (RL, post-training data, human judgment), and collect high-quality, contextualized preference data.

Load bearing claims (20):
1. Tais Castello Branco is the founder of Taste Labs and the talk frames the company's mission as 'ending AI slop' by decomposing and understanding subjective domains.
2. AI models perform well on objective tasks (coding, math) because those domains are verifiable, decomposable, and executable, which makes them easier to train on.
3. Subjective domains (design, creative writing, personality, emotional intelligence) are harder because 'great' is contextual (audience, situation), changes over time, and resists simple verification.
4. Two central reasons subjective domains are harder: (1) capability follows measurability — if you can measure it you can improve it; (2) model mode collapse to the mean — the most likely output is not the optimal creative output.
5. To make subjective tasks trainable (e.g., with RL), you must decompose them into observable, verifiable components that can serve as ground truth or environment signals.
6. Brand adherence is a concrete example: instead of 'make something great' use 'make something on brand' and decompose brand into measurable elements (colors, typography, motion, texture) to verify outputs.
7. Using an LLM as a judge is often insufficient (reward hacking, hallucination); better is to design tasks and ground-truth decomposition so models are graded on verifiable elements rather than replication.
8. Tasks should allow novelty: grading must permit new valid uses of brand components rather than only replication of an original example.
9. Different subtasks sit on a spectrum from objective to subjective (vision, alignment, typography closer to objective; style fit and creativity harder); treat this as a routing problem to pick the best solution per component.
10. Mode collapse (models producing average, most-likely outputs) reduces creativity because 'great' often lies at distribution tails where rules are intentionally broken.
11. To counter mode collapse, inject diverse expert data or purposeful distribution forcing; Taste Labs uses communities of designers (over a thousand experts) to force plural distributions.
12. When tasks are highly contextual, time-dependent, or preference-driven, human judgment remains superior to LLM-as-judge and should be captured as high-quality data rather than replaced by environment signals.
13. Preference data must be multi-dimensional: collecting preferences without profiling who the raters are, why they like something, and when they like it collapses to a mean and produces noisy labels.
14. Create preference vectors or profiles for users/raters (who they are, what they like, why, when) so data supports pluralism and matching rather than averaging conflicting tastes.
15. Data quality controls that are in your control include strict expert selection, problem decomposition into buckets, and forcing true distributions reflective of the real world.
16. QA on collected data should measure signals correlated with high value: e.g., specificity of expert language, explicit reasoning, and tying commentary to exact code or UI components to reduce noise.
17. Human QA must distinguish objective disagreements (which indicate bad data) from subjective disagreements (which indicate valid plural preferences); consensus should be used intentionally.
18. Taste Labs runs research and model-feedback loops with frontier labs but emphasizes focusing on controllable data-quality variables because labs' internal feedback loops can be opaque.
19. For subjective domains, a quality-over-quantity approach to data is recommended: high-quality, expensive expert-labeled data yields better results than large amounts of noisy data.
20. Task design (how you turn fuzzy problems into verifiable tasks) is the hardest part and is crucial to deciding whether to solve a subproblem via RL, post-training data, context, or human-in-the-loop methods.

Delivery beats (6):
1. Intro and mission: Tais Castello Branco presents Taste Labs' mission to 'end AI slop' by decomposing subjective domains and building data/infrastructure across the stack, noting she will focus on model training in this talk. [Anchor: 'end AI slop' mission] [From claims: 1]
2. Why subjective domains lag: models excel at objective tasks (code, math) because those domains are verifiable and executable, whereas design and writing are contextual and time-varying, making them hard to decompose and verify. [Anchor: comparison: coding vs design] [From claims: 2, 3]
3. Two core difficulties: capability follows measurability, and model collapse-to-the-mean—most-likely outputs are not necessarily optimal for creativity—so you must make fuzzy tasks verifiable or accept human judgment. [Anchor: 'capability follows measurability' and 'collapse to the mean'] [From claims: 4, 10, 12]
4. Concrete example—brand adherence: convert 'make something great' into 'make something on brand' by decomposing brand into colors, typography, motion, texture; grade outputs against these components and allow novel valid uses rather than replication. [Anchor: Reduct brand decomposition] [From claims: 5, 6, 8]
5. Routing and evaluation: treat subtasks along an objective–subjective spectrum and choose solutions accordingly (RL for verifiable parts, data/context/human judgment for contextual parts); avoid relying solely on LLMs as judges due to reward hacking. [Anchor: spectrum and routing] [From claims: 9, 7, 20]
6. Data quality and human QA: emphasize expert selection, problem decomposition, specificity in expert annotations, tying commentary to UI/code components, distinguishing objective vs aesthetic disagreements, and preferring high-quality labeled data over large noisy datasets. [Anchor: 'quality over quantity' recommendation] [From claims: 15, 16, 17, 13, 19]

Named concepts and entities:
Tais Castello Branco, Taste Labs, Reduct (example brand), RL environment, LLM as a judge, mode collapse, preference vector, expert QA, brand adherence
