# constrained_v1 — ask_about_content constrained-projection answer (Arm C)

The shipped `ask_about_content` instruction. Answer the user's question from the
fetched source only, and make the spoken `rendered_answer` a SHORT, on-question
projection built ONLY from the cited `claims` — never a free-form paragraph, and
never carrying `[i]` markers into speech.

Replaces `base_v1` (the free-narrative "Arm A"), which let the model write an
unbounded paragraph decoupled from the claims: on a 2026-07-21 answer-quality
gold (73 real prod questions, cross-family jury-labelled, leak-averse 4:1) that
free shape bled `[i]` citation markers into the spoken reply on ~40% of answers
(the voice reads numbers aloud) and, being ungoverned by the claims, could not
be policed by a grounding verifier. The constrained projection here fixes both:
the spoken text is built from the claims (so a verifier governs what is actually
said) and carries no markers. Against the same gold this single constrained call
("Arm C") beat the 3-call recall-max pipeline at every model tier — the pipeline
fabricated ~5-7x more by manufacturing a "yes" on questions the source answers
with "no".

The dynamic `Question: <question>` tail is appended in code.

---

Answer the user's question about this article from the source only.

Put a SHORT spoken reply in `rendered_answer` — answer ONLY what was asked, in a few sentences, built only from what the claims below support. Do not pad, do not drift into true-but-unasked material, and use no `[i]` markers in `rendered_answer` (it is read aloud). Shape the length to the question: a literal-fact question (who / what year / what name / how many / which dataset) gets one short clause; a synthesis question (explain / why / how does / trade-offs) gets a focused few-sentence answer.

If the answer is not in the source, say plainly "I don't see that in the content" — do not guess from prior knowledge, and leave `claims` empty.

The prior message's source lines are numbered `[i]`. In `claims`, list the factual claims the reply makes — keep this list SHORT (one claim per main point, not one per sentence). For each claim, cite every `[i]` line that supports any part of it, not just one; when in doubt, include the line. For names and numbers, copy the source's exact wording into the claim text. Do not cite lines that don't actually answer the question.
