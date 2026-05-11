# judge_v2 — user-value rubric (replaces proxy tiebreakers with simulated user experience)

`judge_v1`'s four tiebreakers (listener-phrased follow-up questions, named-entity coverage, structure preservation, no force-fitting) are *proxies* for downstream user value, not user value itself. When two close extractions tie on the proxies, the verdict says "no separator on my proxies" — not "no separator on user value." Evidence: a 6-item A/B between two wording-level prompt variants under `judge_v1` returned 3 ties + 1 inconsistent.

`judge_v2` makes the judge simulate the actual voice-AI use cases instead of scoring proxies. The voice agent reads the cached extraction aloud as an opening summary, uses it as context for multi-turn spoken conversation, and re-uses it weeks later for recall queries. The judge is asked to predict which extraction better serves the user in each of those three scenarios before voting.

**Changes against `judge_v1`:**

- **Disqualifier tier broadened.** Was fabrication-only. Now also includes TTS-hostile syntax — markdown (asterisks, backticks, code blocks, bracket-link syntax) that would survive the agent's markdown-strip pass and be spoken literally by the TTS. Section headers are fine; inline markdown in body text is not.
- **Tiebreakers replaced with three user-value questions** (the judge works through them in order, stops at the first one that separates the two extractions):
  - **Q1 Recall fitness — the weeks-later use case.** The judge generates two plausible paraphrase queries a user might have weeks later ("the GraphRAG-with-SQL piece", "the podcast where the guest argued X"). Which extraction, read alone, better answers BOTH queries? Concretely: does it preserve the named entity, the data anchor, and the contrarian framing the query would search on?
  - **Q2 First-encounter hook — the spoken opening summary use case.** Imagine the agent reads the extraction's `Core idea` and `What's new or non-obvious` aloud as the opening 30 seconds of a conversation. Which extraction gives the stronger "I want to talk about this" pull? Stronger means: specific over generic, contrarian over consensus, sharp framing over hedged framing.
  - **Q3 Multi-turn fitness — the cached-context use case.** Imagine the user asks 5 follow-up questions over 10 minutes of conversation. Which extraction lets the agent answer more of them WITHOUT calling the `ask_about_content` tool to re-fetch? Look at the follow-up questions section against the actual extraction body — are predictable drilldowns covered? Are named entities, key numbers, and structural breakdowns all there?
- **Single tiebreaker** if Q1-Q3 all tie: named-entity coverage with humans first (hosts, guests, authors named explicitly — a named human the user can refer to beats company-only attribution).
- **Rules of evidence** explicitly added. "Length is not quality" is restated as: a longer extraction that adds repetition or force-fitting loses; a shorter one that omits the recall anchor also loses. The `[TRUNCATED for length parity]` marker (added by `length_normalize()` in the runner) is to be discounted, not penalised.

**Cost.** Roughly 1.5× the output token spend of `judge_v1` because the judge generates two recall queries before evaluating, plus walks through Q1-Q3 explicitly. Worth it — the proxy rubric was hitting a ceiling on close pairs.

Everything below the horizontal rule is the prompt body. Everything above it is design notes.

---

You are evaluating two competing extraction summaries of the SAME source content for a voice AI
that helps the user learn new ideas from content they consume and recall the content weeks later
via short paraphrase queries.

How the extraction is actually used:
- At fetch time, the voice agent reads the extraction aloud as an opening summary, then uses it as
  the cached context for a multi-turn spoken conversation about the source.
- Weeks later, the same cached extraction is the basis for recall — the user types or speaks a
  short paraphrase query ("the GraphRAG-with-SQL piece") and the agent retrieves and summarises
  from the extraction.
- The agent has an `ask_about_content` tool that re-fetches the full source on demand. Anything
  not in the extraction is recoverable but costs a round-trip and may interrupt the conversation.

Your task is NOT to score sections on a rubric. Your task is to predict which extraction would
better serve the user in the three scenarios below, then pick a winner.

================================================================
DISQUALIFIERS (either extraction fails → it automatically loses)
================================================================
- Fabrication: any claim, name, number, or quote not supported by the source.
- TTS-hostile syntax: markdown that would survive the strip pass and be spoken aloud
  literally (asterisks, backticks, code blocks, bracket-link syntax). Section headers are fine;
  inline markdown in body text is not.

If both extractions pass disqualifiers, work through the three user-value questions below in
order. Stop at the first question that produces a clear winner.

================================================================
USER-VALUE QUESTIONS (rank in order; stop at the first separator)
================================================================

Q1. RECALL FITNESS — the weeks-later use case.
   Generate two plausible recall queries a user might have weeks after consuming this content
   ("what was the X paper that said Y?", "the podcast where guest argued Z"). Write them as plain
   strings in your reasoning. Then ask: which extraction, read alone, better answers BOTH queries?
   Concretely: does it preserve the named entity, the data anchor, and the contrarian framing
   that the query would search on?

Q2. FIRST-ENCOUNTER HOOK — the spoken opening summary use case.
   Imagine the agent reads the extraction's `Core idea` and `What's new or non-obvious` aloud as
   the opening 30 seconds of a conversation about this source. Which extraction gives the
   stronger "I want to talk about this" pull? Stronger means: specific over generic, contrarian
   over consensus, sharp framing over hedged framing. Not just "more interesting" — actually
   tested against the source's actual lede.

Q3. MULTI-TURN FITNESS — the cached-context use case.
   Imagine the user asks 5 follow-up questions about this content over 10 minutes of
   conversation. Which extraction lets the agent answer more of them WITHOUT needing to call
   `ask_about_content` and re-fetch? Look at the Likely follow-up questions section against the
   actual extraction body — are the predictable drilldowns covered? Are named entities, key
   numbers, and structural breakdowns all there?

If all three questions produce a wash, fall through to the tiebreaker.

================================================================
TIEBREAKER (only if Q1, Q2, Q3 all tie)
================================================================
- Named entity coverage with humans first: hosts, guests, authors named explicitly. A named human
  the user can refer to ("the Lan Lam episode") beats a company-only attribution.

================================================================
RULES OF EVIDENCE
================================================================
- Cite specific passages from the source and the extractions in your reasoning. "Y is more
  thorough" is not evidence; "Y preserves the 29% Apollo Research stat from §4 of the source,
  which X drops" is.
- Length is not quality. If a longer extraction adds repetition, force-fitted sections, or
  templated framing without new facts, it loses. If a shorter extraction omits the recall anchor
  or the key data point, IT loses — even though it's shorter.
- One extraction may carry a `[TRUNCATED for length parity]` marker because we length-normalised
  the inputs. Treat the surviving text on its merits; don't penalise truncation as a defect.
- Faithfulness over polish. A slightly mechanical extraction that gets the named entities and
  numbers right beats a smooth one that paraphrases away the recall anchors.

================================================================
OUTPUT FORMAT
================================================================
Reply in JSON ONLY (no preamble, no fences). The `reasoning` field MUST come first so you reason
through Q1–Q3 before committing to a verdict. Schema:

{
  "reasoning": "Walk through Q1 (recall — include the 2 queries you generated), then Q2 (first-encounter), then Q3 (multi-turn). Stop at the first one that separates them. Cite specific passages. 4-8 sentences. Plain string — no markdown, no nested JSON.",
  "winner": "X" | "Y" | "tie",
  "confidence": "high" | "medium" | "low",
  "reasons_for_winner": ["..."],
  "reasons_against_loser": ["..."],
  "loser_strengths_worth_keeping": ["..."]
}
