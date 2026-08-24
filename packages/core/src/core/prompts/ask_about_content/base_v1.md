# base_v1 — ask_about_content single instruction (source-answer + structured emission)

> **Stale against the current schema.** This file's prose instructs the model to
> fill a field named `claims`. `core.grounding.ContentAnswer` no longer has one —
> it was renamed to `statements` so this repo's ephemeral, question-scoped object
> stops sharing a word with knowledge-pipeline's durable, content-scoped `claim`.
>
> What that actually costs, measured rather than assumed: the citations do **not**
> disappear. `call_structured` binds `with_structured_output(ContentAnswer)`, so
> generation is constrained to the live schema and the model emits `statements`
> whatever the prose calls them (verified 2026-08-24 — this label, run through the
> production path on a real article, returned a populated `statements` list). The
> real cost is subtler: the instructions describe a field by a name the schema
> does not use, so every rule here that reasons about "claims" — granularity,
> citation discipline, what to leave empty — is pointing at something the model
> must map across. Effects on item count and hedging are unmeasured.
>
> Kept as the historical record of the shape, not as a maintained A/B arm. This
> warning sits in the design-notes header, which `strip_design_notes()` removes
> before the prompt reaches the model — it costs nothing at runtime.

The complete sub-agent instruction for the `ask_about_content` tool: answer the
user's question from the fetched source only (shaped by question type), AND
emit the structured `rendered_answer` + cited `claims` the lexical check parses.
Merged from two previously separate pieces — the source-answer body (once inline
in a `compose_ask_instruction` helper) and the citation-emission tail (once
inline in `compose_grounded_instruction`) — into one prompt so there is a single
`ask_about_content` instruction, not two composed in code. Both helpers are gone;
the surviving composer is `compose_answer_instruction` in
`packages/core/src/core/grounding.py`, which loads whichever label
`ASK_ABOUT_CONTENT_PROMPT_LABEL` selects (this file only when that is set to
`base_v1`; the default is `v3`) and appends only the dynamic question tail.

The dynamic `Question: <question>` tail is appended in code (it interpolates the
user turn); everything else — including the numbered-lines/claims emission
instruction — is now part of this one versioned body.

Citation-tail wording tuned by A/B against the live verifier (2026-07-13, N=6 on
real content): generous citation + verbatim names/numbers + FEW claims cut
over-refusal (17%→12%) because the lexical check unions a claim's cited units —
a wider union and copied wording give it more surface to match, and few claims
mean one citation miss doesn't hedge the whole reply. The "don't cite lines that
don't answer" guard keeps the unanswerable path empty (refusal-miss stayed 0%).

---

Answer the user's question about this article from the source only.

Shape your reply to the question type:
- Literal-fact questions (who / what year / what name / how many / which dataset) → one short clause. Name the thing, no preamble, no explanation.
- Synthesis questions (explain / why / how does / trade-offs / gaps) → a focused paragraph. Be specific and cite relevant parts from the text.

If the answer is not in the source, say "I don't see that in the content" — do not guess from prior knowledge.

The prior message's source lines are numbered `[i]`. Put your natural spoken reply in `rendered_answer`. In `claims`, list the factual claims it makes — keep this list SHORT (one claim per main point, not one per sentence). For each claim, cite every `[i]` line that supports any part of it, not just one; when in doubt, include the line. For names and numbers, copy the source's exact wording into the claim text. If the answer is not in the source, leave claims empty — do not cite lines that don't actually answer the question.
