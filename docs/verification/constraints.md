# Design constraints — the walls any verification idea must clear

Use this while developing or evaluating a verification idea (a new one, or one
lifted from something you read). Run the candidate down the list: most bad options
hit a wall here in seconds, and the survivors are the ones worth exploring in
`open-problems.md`. Each rule was *earned* from a real failure — the evidence is
inline, so nothing here is opinion.

## Where we're headed

Structural checks (is a citation present + in range) already run **live**, per turn,
observe-only. The semantic check (is the claim *true*) runs **offline**, after the
session. The open direction is getting semantic verification to fire **per voice
turn** — and the wall in the way is latency (constraint 5), which is why most ideas
here live or die on cost, not cleverness.

## The constraints

1. **Fail safe, not dangerous.** A verifier miss must make the agent *over-refuse*,
   never fabricate to fill the gap. Retrieve-then-generate was argued down for the
   reverse failure — a retrieval miss → the model fills from parametric knowledge →
   fails dangerous.
2. **Don't false-reject correct answers.** Over-refusal, not evasion, is what kills
   grounding gates: the lexical in-tool gate spoke on only **27%** of real answers
   (n=87 shadow-run) and was retired. A check that suppresses good answers is worse
   than no check.
3. **Precision over recall.** A false fact spoken as truth is silently corrupting; a
   missed catch is self-correcting (the user asks again). This is why the in-hot-path
   gate was paused and the judge ships observe-only — flag conservatively.
4. **Judge by entailment, not similarity.** Cosine / embedding similarity as the
   grounding arbiter lets semantically-plausible hallucinations pass ("The Semantic
   Illusion," 2512.15068). Entailment is the only valid verdict primitive.
5. **No LLM judge in the live turn.** A Sonnet-class call doesn't fit a voice turn's
   latency budget — so "run it online" means "find a cheap-enough check (deterministic
   or a compact model)," never "run the same judge faster."
6. **CPU-only production.** NA prod is a CPU-only docker-compose box; the "<200 ms"
   figures for compact NLI models assume GPU and don't hold here. Any live-tier plan
   that needs a GPU is dead unless it's a hosted endpoint.
7. **Voice can't show citations.** The user can't see a `[i]` marker or skim the
   source — markers must never reach TTS, and a hedge must name the *kind* of
   unconfirmed thing ("I can't confirm the figures"), never re-speak the wrong value.
8. **Grounded ≠ true.** Verification checks faithfulness to the source, not the
   truth of the source. A faithfully-relayed false claim from a wrong article passes,
   and that's the correct scope boundary — truth-of-source is out of frame.
9. **Calibrate a judge before trusting it.** Any LLM judge earns trust only against a
   human gold first, and should be cross-family to the agent (avoids same-family
   self-preference, 2410.21819). Sonnet-5 passed the 100-claim gold (leak-recall
   0.94); Haiku failed it (0.44, 3 leaks) — same task, untrusted instrument.
10. **Prod and eval must score identically.** The numbered-source format is a
    single-writer shared by production and the offline eval runners, so scores can't
    drift. Any new verifier owes an offline eval path built on the same substrate.
