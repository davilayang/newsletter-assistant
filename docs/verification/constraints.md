# Design constraints — the walls any verification idea must clear

Use this while developing or evaluating a verification idea (a new one, or one
lifted from something you read). Run the candidate down the list: most bad options
hit a wall here in seconds, and the survivors are the ones worth exploring in
`open-problems.md`. Most rules were *earned* from a real failure in this repo
(evidence inline); a couple are established results from the literature, flagged as
such — so this is close to fact, not opinion.

## Where we're headed

Structural checks (is a citation present + in range) already run **live**, per turn,
observe-only. The semantic check (is the statement *true*) runs **offline**, after the
session. The open direction is getting semantic verification to fire **per voice
turn** — and the wall in the way is latency (constraint 7), which is why most ideas
here live or die on cost, not cleverness.

## The constraints

1. **Fail safe, not dangerous.** A verifier miss must make the agent *over-refuse*,
   never fabricate to fill the gap. Retrieve-then-generate was argued down for the
   reverse failure — a retrieval miss → the model fills from parametric knowledge →
   fails dangerous.
2. **Don't false-reject correct answers.** Over-refusal, not evasion, is what kills
   *live* grounding gates: the lexical in-tool gate spoke on only **27%** of real
   answers (n=87 shadow-run) and was retired. A check that suppresses good answers is
   worse than no check.
3. **Precision over recall.** A false fact spoken as truth is silently corrupting; a
   missed catch is self-correcting (the user asks again). This is why the in-hot-path
   gate was paused and the judge ships observe-only — flag conservatively. *Caveat:*
   conservative *flagging* is safe post-session (nothing is suppressed); conservative
   *gating* — suppressing speech live — is the exact failure constraint 2 killed.
   Don't use this rule to justify a live coarse hedge.
4. **Similarity is not a grounding verdict.** Topical proximity (cosine / embedding
   similarity) can't distinguish an entailed statement from a contradicted-but-related
   one, so it's invalid as the *final* grounding arbiter — plausible hallucinations
   pass ("The Semantic Illusion," 2512.15068). The verdict must test logical
   *support* (does the source entail the statement). Similarity is still fine — even
   useful — as a *retrieval* step that finds units to then entail-check; the wall is
   the verdict, not retrieval. *(Literature-earned, not an in-repo A/B.)*
5. **Check the spoken prose, not just the statements.** A verifier that scores `statements`
   but not the `rendered_answer` that actually ships is unsound by construction: the
   tool generates the two independently, so the spoken prose can assert what no statement
   covers and escape statement-level checking entirely (`approaches.md`, failure F09). A
   candidate that verifies statements and *assumes* the spoken text is covered fails here.
6. **Per-statement grounding is not whole-answer grounding.** Individually-grounded
   statements can compose into a false whole (cross-statement composition, D-FActScore
   2402.05629). A composition-license gate was built to catch this and **killed** —
   it added a leak + instability for nothing (`approaches.md` Graveyard, Arm C). So
   the wall is "don't *assume* per-statement entailment is sufficient," not "bolt on a
   composition gate." A candidate that verifies statements independently and calls it done
   fails here.
7. **A live check must fit the turn's latency budget.** The wall is latency, not
   "an LLM": a Sonnet-class judge can't fit a voice turn, but a small fast model (a
   cheaper OpenAI tier, or a low-latency hosted endpoint) may — *if* it also clears
   calibration (10). So "go live" means "find a check fast enough **and**
   trustworthy enough," not "no model allowed." Evidence caveat: the fast/cheap
   options tried so far each failed one of those — Haiku was fast but too lenient on
   fabrication (10), Groq hosted no cross-family `json_schema` model, and Ollama
   Cloud can't do structured output at all.
8. **Voice can't show citations.** The user can't see a `[i]` marker or skim the
   source — markers must never reach TTS, and a hedge must name the *kind* of
   unconfirmed thing ("I can't confirm the figures"), never re-speak the wrong value.
9. **Grounded ≠ true.** Verification checks faithfulness to the source, not the
   truth of the source. A faithfully-relayed false statement from a wrong article passes,
   and that's the correct scope boundary. Concretely: a candidate proposing to check
   statements against a general knowledge base or web search, *instead of* the fetched
   source, is out of scope here — not merely deprioritized.
10. **Calibrate a judge before trusting it.** Any LLM judge earns trust only against a
    human gold first, and should be cross-family to the agent (avoids same-family
    self-preference, 2410.21819). Sonnet-5 passed the 100-statement gold (leak-recall
    0.94); Haiku failed it (0.44, 3 leaks) — same task, untrusted instrument.
    *(Distinct from 11: 10 is whether the judge itself is reliable; 11 is whether prod
    and eval score it on the same substrate — both must hold.)* The independence half
    of this rule is now code-enforced, not just design discipline: which model judges
    a live session is declared under `judges.session_scores` in `config/models.yaml`
    (`core.verification.resolve_runtime_judge`, falling back to `claude-sonnet-5` only
    when that role is undeclared), and `core.judges.assert_not_subject` refuses to
    resolve a judge equal to `primary` or `sub_agent_primary` — the model producing
    the `ask_about_content` answers this subsystem grades — even when a caller passes
    an explicit `model=` override. When the five prompt-injection probes in the
    `turn_decisions` merge gate were re-run under the declared cross-family judge
    (previously run under a self-judging configuration), all five passed.
11. **Prod and eval must score identically.** The numbered-source format is a
    single-writer shared by production and the offline eval runners, so scores can't
    drift. Any new verifier owes an offline eval path built on the same substrate.
12. **A spoken answer is multi-turn and multi-reference — check it against its full
    source-derived context, not one call's statements.** A spoken turn draws on more than the
    statements of a single `ask_about_content` call: the extraction-narrative for that content, statements
    from other drill-downs, and prior grounded turns — all source-derived. A verifier that
    scores the spoken turn against one call's statements alone false-rejects legitimately
    narrative-blended content, so its "ungrounded" signal measures noise, not drift (observed
    2026-08-10 in a prod session with three contents interleaved: a drill-down answer's
    added qualification traced to the extraction-narrative in context, not the call's statements). The
    reference set is assembled per-`content_id` from all *source-derived* context (statements ∪
    extraction-narrative) — NOT the model's parametric additions or ungrounded prior turns, which
    is exactly what should still fail (stays inside constraint 9's source boundary; the
    narrative is a source-proxy, not a general knowledge base). Caveat: the extraction-narrative is
    itself unverified (its own check is a later phase), so a spoken-vs-narrative pass inherits
    the narrative's fidelity — sound for an observe-only monitor, not a hard gate.

    **Shipped narrower than "per-`content_id`": causal, not total** (`spoken_faithful`,
    2026-08-10). The premise for a judged turn is every statement from every earlier drill-down
    on the same `content_id` *up to and including the turn being judged* — not the whole
    session's statements on that `content_id`. This still clears the constraint: the rule above
    is about widening the reference set enough to stop false-`orphan`s on legitimately
    carried-forward context, and a later turn's statements cannot have grounded an earlier
    one, so including them could only mask real orphans, never prevent a real
    false-`orphan`. It still never crosses `content_id`, so a cross-article confusion stays
    visible, satisfying the source-boundary half of this constraint too.
