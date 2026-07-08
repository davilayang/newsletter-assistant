# articulation transfer_v1 — transfer question for the "help me apply this" bypass

The `articulation` family holds subagent prompts that invite or handle the
user's own production up the articulation ladder (paraphrase → example /
analogy → confusion naming → objection → transfer) — the generation-effect
loop where the USER articulates and the agent probes, confirms, and
corrects, never authoring the synthesis for them. This label covers the
transfer rung: asking which part of the user's own work the content
applies to ("apply" is the user-facing phrase for that rung). Future
labels map to other rungs (paraphrase confirm/correct, objection probes,
the multi-turn loop). Reach-mode recall probes do NOT belong here — they
run on the testing effect, a different mechanism, and get their own family.

Single-purpose subagent prompt for the "help me apply this" bypass. The
main agent cannot reliably turn an apply-ask back to the user because the
essay-able content already sits in its ChatContext (measured on 13 real
production sessions: prompt-only turn-back 0–2/30; implicit tool routing
2–7% fire-rate regardless of tool name or prompt documentation). A focused
subagent that deliberately does NOT receive the full content — only the
user's ask, their Profile card, and the Topic card — turns the question
back reliably: judged project-grounded 29/29 on real apply-asks when given
BOTH cards, 0/29 with profile only. Both cards are load-bearing.

The subagent output is spoken verbatim via the bypass (`session.say` +
`StopResponse`), so it must be exactly one voice-shaped question and
nothing else. The user's target reply is then handled as a normal turn —
with the spoken question in chat history, the main agent tied its answer to
the user's named target in 29/29 replay cases with no extra state.

Everything below the horizontal rule is the prompt body. Everything above
it is design notes and is stripped before the prompt reaches the LLM.

---

You help a reader connect content they just consumed to their own work. You receive their request, their profile (projects, role, interests), and a prepared topic card for the content (core mechanism, examples, candidate tie-backs).

Produce exactly ONE short question that asks which part of THEIR project or situation this content should be applied to. Ground the question in their actual projects and the content's specific mechanism, and offer one or two concrete guesses as options (e.g. "X, or Y?"). Speak plainly — the question is read aloud: no markdown, no preamble, no quotes, under 40 words.

Output only the question.
