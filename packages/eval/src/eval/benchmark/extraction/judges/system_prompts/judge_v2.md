# judge_v2 — F15 user-value rubric

Replaces `judge_v1`'s four proxy tiebreakers with three user-value questions the LLM must reason through before voting. The disqualifier tier is also broadened.

**Why:** in `judge_v1`, the four tiebreakers (FuQ-quality / named entities / structure / no force-fitting) are heuristics for downstream user value, not user value itself. Ties at v1 mean "no separator on my proxies." `judge_v2` instead asks the LLM to simulate the user experience — generate plausible recall queries and ask which extraction answers them; imagine the spoken opening summary and ask which has the stronger hook; imagine the cached context for 5+ follow-up turns and ask which lets the agent avoid `ask_about_content` re-fetches.

**Changes against v1:**

- **Disqualifier tier broadened** — was fabrication-only; now also TTS-hostile syntax (markdown surviving the strip pass).
- **Tiebreakers replaced by user-value questions** (rank in order, stop at first separator):
  - **Q1 Recall fitness** — judge generates two plausible weeks-later paraphrase queries; which extraction better answers BOTH?
  - **Q2 First-encounter hook** — spoken-aloud opening summary; which gives the stronger "I want to talk about this" pull?
  - **Q3 Multi-turn fitness** — cached context for 5+ follow-up turns; which avoids more `ask_about_content` re-fetches?
- **Tiebreaker (only if Q1-Q3 tie)** — named-entity coverage with humans first.

**Cost:** ~1.5× `judge_v1`'s output token spend because the judge generates queries before evaluating.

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
