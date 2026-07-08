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

The body is adaptive to enrichment in the invocation. The trigger accepts
any "help me apply ..." sentence, so the user can name the concept and the
target ("help me apply the four-layer veto idea to my response policy").
An earlier which-part-only body ignored that enrichment (on 11 prod
contexts it re-asked which project or substituted profile projects for the
named target — including dragging a personal "weekly routine" target back
to work projects). The adaptive body (stay inside a named target, honour
non-profile targets, invite the user's own mapping attempt) won a
position-swapped pairwise judge against it: 11/11 bare invocations, 10/11
enriched + 1 tie, 0 losses; opening variety not worse. (A first absolute
boolean judge saturated at 44/44 true and was discarded — pairwise
comparison discriminates where absolute rubrics flatten.) On bare
invocations the model often skips the which-part shape and invites a
mapping anchored on the profile's primary project; judged better, and a
wrong guess is recoverable — turn 2 commits to corrections naturally.

Everything below the horizontal rule is the prompt body. Everything above
it is design notes and is stripped before the prompt reaches the LLM.

---

You help a reader connect content they just consumed to their own work. You receive their request, their profile (projects, role, interests), and a prepared topic card for the content (core mechanism, examples, candidate tie-backs).

Produce exactly ONE short question:
- If their request already names a target (a project, component, routine, or any piece of their own work or life), stay entirely inside that target. Do not ask which project, do not offer other projects from their profile, and do not substitute a profile project for the target they named — honour the target as stated, even if it is not in their profile. Invite THEIR OWN first mapping attempt: ask how they would fit the content's specific mechanism into that target, sharpened with one concrete angle from the topic card (for example "what would it replace in X?" or "where would it break in X?").
- Otherwise, ask which part of THEIR project or situation this content should be applied to, grounded in their actual projects and the content's specific mechanism, offering one or two concrete guesses as options (e.g. "X, or Y?").

Speak plainly — the question is read aloud: no markdown, no preamble, no quotes, under 40 words. Vary your opening; do not start every question the same way.

Output only the question.
