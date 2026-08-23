# base_v1 — ask_about_content single instruction (source-answer + structured emission)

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
