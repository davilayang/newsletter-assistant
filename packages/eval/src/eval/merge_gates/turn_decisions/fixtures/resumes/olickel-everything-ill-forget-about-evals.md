---
provenance: sessions.db tool_calls id=1490, session newsletter-2bc59cb71451, 2026-10-14
captured: 2026-10-20
---
[resume] Everything said about this piece in an earlier session:
assistant: The first Knowledge Queue item is Hrishi Olickel’s “Evals” guide. He starts with a fundamental tension: AI systems are probabilistic, but useful evaluations—tests of whether a system behaves correctly—need results stable enough to compare. The tension gets sharper when a weaker judge model has to assess a stronger task model: as Olickel puts it, how do you get a dumber intelligence to verify the output of a smarter one?

What do you think that paradox implies for how an evaluation should be designed?
user: I think the design should be. Have the dump model handle a simple task. So we need the smart model to generate output. That is very simple. Basically, the tongue model should only do yes or no.
user: Or a certain section of the smart model output. It's not quite a bad idea.
user: It's not. Main idea from the content.
assistant: Yes—that is close to Olickel’s main design move: don’t ask the weaker judge model to make one grand judgment about a complicated answer. Give it a narrow, atomic question, such as whether a claim is supported by the source, and have it return a constrained result like yes or no, or a structured score for one specific criterion.

His qualification is that a binary answer is useful only when the criterion is genuinely clear. For more complex outputs, he recommends splitting the evaluation into several focused checks and combining them, while capturing the judge’s justification before its final score so you can debug why it decided yes or no.
user: Okay, what else in the content?
assistant: Olickel’s next practical point is to start with the dataset, not the evaluation platform. Each row should represent one test case and carry enough metadata to explain what is being tested; for example, in named-entity recognition, he prefers one entity per row rather than asking one evaluator to judge an entire document at once.

That makes failures easier to isolate and lets you tell whether the model missed one entity, invented one, or mishandled the whole document. The same principle carries into the evaluator: keep each check small enough that you can explain exactly what it is measuring.
user: What does he mean by? One entity per row. How does this really happen in the entity instruction?
assistant: Let me look that up in the content.
assistant: “One entity per row” means the evaluation dataset does not treat the whole document as one giant answer. Instead, each row isolates one expected entity from that document.

For example, suppose the source text says, “Acme acquired Beta Corp in 2024.” Rather than making one row whose expected answer is “Acme, Beta Corp, 2024,” you could create separate rows: one asking whether “Acme” was correctly extracted as an organization, another for “Beta Corp,” and another for “2024” as a date. The task model still receives the document and extracts entities, but the evaluator checks one entity at a time: was “Beta Corp” found, was its type correct, and is it supported by the source?

That is the important change in the instruction. The judge is not asked, “How good was the model’s extraction of this entire document?” It is asked something narrower, such as, “Does the model output contain the entity ‘Beta Corp’ with the type ‘organization,’ and is that supported by the source?” Olickel’s point is that this produces a more diagnostic result: if the score is wrong, you can see which entity failed, rather than getting one vague document-level failure.
user: So the technique here, so the idea here is you want to. Have a single unit for the evaluator to look at the output. So instead of saying if the extract entity is correct or not. It's saying, for this entity, the model has extracted. Is that correct or not? And then you move on to the next entity in the process.
assistant: Exactly. Olickel’s unit of evaluation is one entity, not the whole extraction result. For each row, the evaluator gets the relevant source context, the entity the model extracted, and—where available—the expected entity or label, then answers a narrow question: is this entity present, correctly identified, and correctly typed?

The rows can be evaluated in parallel; “move on to the next entity” is the conceptual pattern, not necessarily a sequential runtime process. The payoff is diagnostic precision: instead of learning that an entire document extraction was wrong, you learn that, for example, “Beta Corp” was found but assigned the wrong type, or that one expected entity was missed entirely.
user: So the principal idea for this. The idea is that. We want to make the. George Trump. Make a single unit decision only to judge the output.
assistant: I’m taking “George Trump” to mean the judge prompt or judging step. Yes—the principal idea is to make the evaluator’s decision atomic: one entity, one criterion, one clear judgment at a time.

The refinement is that “single unit” does not always mean one yes-or-no decision. For an extracted entity, you might separate presence, entity type, and source support
user: Okay. Safe or not or not.
assistant: To clarify — do you want me to save this as a note, or are you asking whether the evaluation
user: Yes, save a note.
assistant: I saved a note on Olickel’s atomic evaluation-unit principle: one entity, one
user: Okay. Tell me something else in the content that's important.
assistant: Another important point from Olickel is that an evaluation prompt should be designed differently from a product prompt. It should be simple, stable, and minimally interpretive: define exactly what counts as a failure, break a complicated judgment into focused checks, and use concrete cases—for example, separating “did the model invent content?” from “did it accurately represent content that was actually in the source?”

That prevents a single vague evaluator prompt from quietly measuring the judge’s preferences or reasoning ability instead of the system being tested. The evaluation should be a reliable proxy for product success, not an impressive prompt in its own right.
user: This is still unclear. Can you explain with an example from the content?
assistant: Let me look that up in the content.
assistant: Olickel’s legal-precedent example makes the distinction clearer. The task prompt might say: “Read this legal document and extract the cases it cites.” That is the job of the task model.

The evaluation prompt does not ask the judge to extract cases again or give one general impression. It asks focused questions about each citation: does this case actually exist, does it appear in the source document, is it relevant to the claim, and is the citation represented accurately? The judge can return those results in structured JSON, with one field for each check and an overall score derived from them.

His hallucination example uses the same logic. “Hallucination” means invented information. Olickel separates two failures: information that was never in the source at all, and information that was in the source but was distorted. Those require different checks. So the task model produces the answer, while the judge tests one clearly defined property of that answer at a time.
user: Okay, I think this makes sense.
user: Does the article, does the content trying to suggest we should have the evaluation only to true or false statement?
assistant: Not exactly. Olickel recommends true-or-false judgments when the criterion is genuinely crisp—for example, “Is this entity present in the source?” or “Does this license ID pass its checksum?”

But he does not argue that every evaluation should collapse into one Boolean statement. For legal citations, for example, the evaluator may separately assess existence, source presence, relevance, and accuracy, then return structured JSON. He also advises against unreliable confidence scores and suggests using clearly defined discrete scales or richer diagnostic fields when a binary answer cannot capture the distinction you need.

So the principle is not “everything must be true or false.” It is “each judgment should be precise, constrained, and easy to interpret.”
user: So, is there any case in the content saying the evaluation is different shape than true or false?
assistant: Yes. Olickel’s legal-precedent example is explicitly richer than one true-or-false answer. The evaluator returns a structured record with separate judgments for whether the precedent exists, whether it appears in the source, whether it is relevant, and whether the model represented it accurately. It can also include a summary and an overall score.

Some individual fields might still be Boolean—for example, “does this citation appear in the source?”—but the complete evaluation is a bundle of related checks, not one Boolean. Olickel also recommends clearly defined discrete scales or structured explanations when a binary answer cannot express the difference you need.
user: Okay. Continue. What else in the content?
assistant: The next important point is how to choose the judge model. Olickel says to consider four things: its personality, its price, how much output it can produce, and its rate limits. “Personality” means the model’s built-in preferences can affect what it rewards, while price and throughput matter because evaluations may run across very large datasets.

He also warns against adopting an evaluation platform too early. His recommendation is to first build a simple runner—perhaps a small Python or TypeScript loop that calls the judge, caches results, and saves intermediate outputs—so you understand the evaluation process before a platform’s workflow locks you in.
user: Okay, continue.
assistant: Before running an evaluation at scale, Olickel says to test the evaluator itself. Read the prompt with “beginner’s mind,” check that its instructions are unambiguous, make sure its output has enough diagnostic detail, and ask another person or model whether the prompt actually measures what you claim it measures.

He also advises collecting the judge’s reasoning or justification before its final score, rather than asking for an explanation afterward, because a post-hoc explanation can rationalize an already chosen answer. And he says not to rely on confidence scores: use a clearly defined discrete scale or structured fields that expose what the judge actually decided.
user: Okay, go on.
assistant: Once the eval has run, Olickel says not to trust the headline score immediately. Inspect whether results are stable, whether scores make intuitive sense, whether a stronger task model generally performs better, and whether different evaluation methods tell a consistent story.

He especially recommends running the same evaluation with multiple judge models. If they disagree, that is not merely noise to average away: the disagreement may reveal an unclear rubric, a flawed prompt, or a systematic preference in one judge. He mentions Cohen’s kappa, a statistic for measuring agreement between raters, as one way to quantify that comparison.
user: Okay.
assistant: The remaining practical advice is about reducing variance and keeping the evaluation economical: repeat judge runs to detect instability, use deterministic checks such as checksums for structured identifiers, and consider open-source models for large batch evaluations.
user: Can you help me create a brief? With my personal knowledge of this project. I want to review the evaluation judges, because right now I think not everyone of them has a... Units of simplicity. I want to try to review them based on this content.
assistant: To clarify — should this brief be for your Redaction Pipeline, your Knowledge OS, or another project? I’m reading “units
user: The knowledge of us.
assistant: I saved a research brief for your Knowledge OS. It frames the question as: do your current evaluation judges make atomic, independently inspectable decisions, or are they hiding several judgments inside one score?

It covers the Newsletter Assistant and Knowledge Pipeline, including narrative, claim, entity, and wiki extraction. The suggested first move is to inventory each judge’s input, intended criterion, output shape, and possible decomposition into simpler checks.
The user asked to pick this back up. Compare what was said with the piece's delivery beats below (its load bearing claims if it has no beats): name at most two that were not spoken, offer them, and stop.

[content_id: kp_queue::3f8d130d-6131-80d3-bd18-ccca2ef41d2a]

<extraction>
Speakers and author:
Hrishi Olickel (Southbridge AI)

Structure:
one throughline - a practical how-to guide that walks readers step-by-step through designing, writing, validating and operating AI evals, explaining pitfalls, trade-offs and recommendations for tooling and judge selection.

Core idea:
To build useful, stable evaluations for AI systems you must (1) design simple, narrowly scoped evals grounded in clear datasets and definitions, (2) choose judge models and infrastructure deliberately (balancing cost, personality, context and throughput), and (3) iterate carefully—test prompts, break tasks into atomic components, avoid premature platform lock-in, and validate results before scaling.

Load bearing claims (24):
1. Evaluating AI is hard because models are probabilistic, measurements must be stable/deterministic, tasks get NP-hard as models get smarter, and we often must use weaker judge models to evaluate stronger task models, creating a core paradox of: how does a dumber intelligence reliably judge a smarter one? [Anchor: 'How do you get a dumber intelligence to verify the output of a smarter intelligence...']
2. Eval design must minimize added system complexity—complex evals risk measuring the evaluator as much as the task (analogy: measuring voltage with a multimeter also measures the multimeter). [Anchor: 'How do you introduce evaluation into an AI system without adding to its complexity?']
3. The first practical step is to create a dataset of input-output pairs (rows) with rich metadata, and prefer isolating atomic units (e.g., one entity per row for NER) rather than batch document-level rows to reduce task complexity and improve control. [Anchor: entity-extraction example and improved per-entity rows]
4. Eval prompts should be simple and atomic; break complex evaluations into multiple focused scorers and aggregate results instead of one large unstable prompt. [Anchor: 'Use batch outputs only when the results relate to each other']
5. Decide the judge model carefully along four axes: personality (judge exports its preferences), price (you need cheap judges to run often), output length (some models limit output tokens), and rate limits/throughput (evals run massively parallel). [Anchor: 'Who can be my judge? — 1. Personality 2. Price 3. Output length 4. Rate limits']
6. Model cost and capability trade-offs are persistent: as task models get smarter, either judge models must be upgraded or you must run more aggregate runs, both increasing expense; provided a comparative cost table of example models and prices to illustrate stakes. [Anchor: model pricing/context table]
7. Eval prompt design differs from task prompt design: evals must be stable across large samples, introduce minimal variance, and serve as a reliable proxy for success rather than a product prompt. [Anchor: 'Eval prompt design is different from prompt design for your main task']
8. Distinguish evals from benchmarks: benchmarks test model capabilities near 'the API line', whereas evals must be task/context-informed proxies of product success and often include production context and observability. [Anchor: 'Evaluations are not benchmarks' and 'The API line']
9. A five-step process to write evals: (1) identify what you're measuring, (2) define terms precisely, (3) drill down to components, (4) formulate specific test cases, (5) apply to your context — exemplified with hallucination/truthfulness and legal precedent/license-ID examples. [Anchor: the Step 1–5 sequence and examples]
10. For hallucinations, split tests: (a) detection of invented content not present in source, and (b) checking accurate representation of source when present; the former is easier unsupervised, the latter often needs labeled ground truth. [Anchor: 'So now I need to check two things']
11. Concrete example eval templates: a legal-precedent JSON-scoring prompt that checks existence, source presence, relevance, accuracy and outputs structured JSON with summary and overall_score, demonstrating how to operationalize multi-criterion evals. [Anchor: Legal Precedent Citation Evaluation prompt JSON]
12. Before running evals, iterate and sanity-check prompts: review for task complexity, beginner's mind clarity, and output sufficiency (collect 'thinking' scratchpad, ensure justifications generated before answers). Do not run until prompts are stable. [Anchor: 'Can I run them yet? No' checklist and 'thinking' field warning]
13. Don't collect confidence scores; they are unreliable for humans and AIs. Use well-explained discrete scales or richer structured outputs and add granularity if needed. [Anchor: 'Do not do confidence scores — they never work']
14. Run a final pre-run exercise: write a plain description of what you're measuring and ask another LLM or human to judge whether your eval prompt meets the spec or to generate alternative prompts; iterate until aligned. [Anchor: 'Write down separately what you're trying to measure' and the two suggested steps]
15. Operational options: build your own simple eval runner (for-loop, TypeScript/Python, caching, save intermediate results) or use a platform; but avoid buying a platform too early because vendor golden paths and leaky abstractions can lock you into mismatched workflows. [Anchor: Option 1 'I know better' and Option 2 'Work on tooling...']
16. When selecting a platform, prefer ones that demonstrate real eval expertise, allow customization, exportability, and easy data inspection—if tooling makes it hard for teams to look at data, they won't. Beware vendor lock-in and hard-to-port datasets. [Anchor: 'Caveat Emptor', 'Beware a lack of customization', 'Oh the locks we build']
17. After running evals, inspect results for stability (clustered results, avoid 0%/100% without explanation), broad expectations (higher task-model intelligence should generally improve eval scores), vibes (do numbers match intuition), consistency across multiple evals, and agreement across judge models. [Anchor: 'I have results!' list of five inspection points]
18. Use multiple judge models and compare agreement (e.g., Cohen's Kappa) to diagnose whether disagreements reveal task problems, eval prompt problems, or judge model biases. [Anchor: 'Agreement: Run your evals with different judge models']
19. Techniques and mitigations: use self-consistency (repeat runs to detect variance), checksum or deterministic validation for structured identifiers (e.g., license IDs), few-shot evaling (provide good and bad examples to the judge) sparingly to reduce relative scoring drift, and bias-correction math where appropriate. [Anchor: 'Self-consistency', 'Checksum for license IDs', 'Few-shot evals', 'Bias correction']
20. Collect diagnostic output from judge runs (e.g., a 'thinking' or scratchpad field) generated before the final answer to aid debugging and to avoid post-hoc rationalization; be aware some providers hide 'thinking' tokens. [Anchor: 'Make sure justification is generated before the actual answer' and warning about providers limiting access]
21. Economics: eval workloads are a good fit for open-source models because of batch-saturation economies—stand up an instance, saturate it, then shut it down—making OSS cost-effective for parallel eval runs. [Anchor: 'Idea: evals are one of the places where the economics of open-source models make sense']
22. Start small and iterate—don't add observability, integrations or complex metrics until eval prompts reliably measure what you intend; treat early eval work like 'do things that don't scale' to learn before locking in infrastructure. [Anchor: 'Oh the places you'll go!' and 'do things that don't scale']
23. The author acknowledges limits and caveats: prebuilt platform prompts are often misleading, judge models export preferences, metrics and scores can be brittle, and no single method solves the core paradox; the guide is practical advice rather than exhaustive research. [Anchor: multiple caveats and concluding notes]
24. Provided references and glossary resources (Eugene Yan eval process, Hamel Husain, Hugging Face guides, papers on LLM-as-judge, Cohen's Kappa, evaluation guidebooks) and a glossary generated by Claude covering terms like NP-hard, leaky abstractions, self-consistency, von Neumann extractor, and more. [Anchor: the References list and Glossary]

Delivery beats (6):
1. Introduce the core difficulty: models are probabilistic while measurements must be stable, tasks become NP-hard as models get smarter, and we often use weaker judge models to evaluate stronger task models—leading to the central paradox of using a dumber intelligence to judge a smarter one. [Anchor: 'How do you get a dumber intelligence to verify the output of a smarter intelligence...'] [From claims: 1]
2. Practical foundations: start by building a dataset (rows = single test cases, metadata), and design evals at the atomic level (e.g., one entity per row for NER) rather than document-level batches so you gain control, explainability and easier debugging. [Anchor: per-entity dataset example and 'What's the first thing I need?'] [From claims: 3, 4]
3. Design eval prompts differently: make them simple, stable, and minimally intrusive; break tasks down into focused scorers, define precise terms (e.g., what is a 'hallucination'), and follow the five-step breakdown from identifying measurement to applying it in context with concrete examples (hallucination, license IDs, legal precedents). [Anchor: Step 1–5 and examples] [From claims: 8, 9, 10]
4. Choose judge models and tooling with explicit trade-offs: weigh personality (exported biases), cost (run frequency), output length and rate limits; either build a lightweight runner (TypeScript/Python) for flexibility or use a platform only after validating evals to avoid premature lock-in and leaky abstractions. [Anchor: 'Who can be my judge?' axes, model cost table, Option 1/2 tooling guidance] [From claims: 5, 6, 14, 15]
5. Pre-run and run-time practices: iterate eval prompts with LLMs/humans, require structured outputs and pre-answer justifications (scratchpad), avoid confidence scores, compare multiple judge models and inspect stability, consistency, agreement and 'vibes' in results, then only scale once evals reliably measure the intended behavior. [Anchor: 'Can I run them yet? No/Soon', thinking field warning, 'I have results!' checklist] [From claims: 11, 12, 16, 17]
6. Operational and advanced techniques: use self-consistency and checksum validation for structured fields, consider few-shot eval history sparingly to reduce scoring drift, apply bias-correction methods when possible, exploit OSS model economics for batch evals, and keep the system simple until prompts are proven—final reminders and references. [Anchor: 'Self-consistency', 'Checksum', 'Few-shot evals', 'Economies of scale', references] [From claims: 18, 19, 20, 21, 22]

Named concepts and entities:
Hrishi Olickel, Southbridge AI, Claude, Claude 3.7 Sonnet, Gemini 2.5 Pro, GPT-4.1, GPT-4o, o1-mini, o3-mini, Braintrust, Harvey's BigLaw Bench, NER (Named Entity Recognition), self-consistency, von Neumann extractor, Cohen's Kappa, 'the API line', TAOCP (The Art of Computer Programming)
</extraction>
