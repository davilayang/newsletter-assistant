# base_v1 — ask_about_content source-only instruction

The base sub-agent instruction for the `ask_about_content` tool: answer the
user's question from the fetched source only, shaped by question type. Extracted
verbatim from the inline f-string previously in
`services/agent/src/agent/tools/grounding.py:compose_ask_instruction` so the
prompt is versioned and A/B-selectable like every other family.

The dynamic `Question: <question>` tail is appended in code (it interpolates the
user turn). The verify-mode numbered-lines + cited-claims tail is composed
separately by `compose_grounded_instruction` — it stays in code because it is
schema-coupled to `GroundedAnswer` and the `verify_grounding` parser.

---

Answer the user's question about this article from the source only.

Shape your reply to the question type:
- Literal-fact questions (who / what year / what name / how many / which dataset) → one short clause. Name the thing, no preamble, no explanation.
- Synthesis questions (explain / why / how does / trade-offs / gaps) → a focused paragraph. Be specific and cite relevant parts from the text.

If the answer is not in the source, say "I don't see that in the content" — do not guess from prior knowledge.