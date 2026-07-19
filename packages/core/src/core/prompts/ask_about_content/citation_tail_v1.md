# citation_tail_v1 — ask_about_content verify-mode tail

Appended to the base ask_about_content instruction by
`compose_grounded_instruction` when the verify path runs. Steers the sub-agent
to fill `GroundedAnswer` (`rendered_answer` + cited `claims`) so the code-only
`verify_grounding` check has citable units to match. Schema-coupling to those
fields is guarded by `tests/agent/test_grounding.py::test_grounded_instruction_keeps_schema_markers`.

Wording tuned by A/B against the live verifier (2026-07-13, N=6 on real
content): generous citation + verbatim names/numbers + FEW claims cut
over-refusal 17%→12%, because `verify_grounding` unions a claim's cited units —
a wider union and copied wording give the lexical check more surface to match,
and few claims mean one citation miss doesn't hedge the whole reply. The
"don't cite lines that don't answer" guard keeps the unanswerable path empty
(refusal-miss stayed 0%).

Everything above the `---` line is a design note stripped by `get_prompt()`
before the prompt reaches the LLM; only the body below ships.

---
The prior message's source lines are numbered `[i]`. Put your natural spoken reply in `rendered_answer`. In `claims`, list the factual claims it makes — keep this list SHORT (one claim per main point, not one per sentence). For each claim, cite every `[i]` line that supports any part of it, not just one; when in doubt, include the line. For names and numbers, copy the source's exact wording into the claim text. If the answer is not in the source, leave claims empty — do not cite lines that don't actually answer the question.