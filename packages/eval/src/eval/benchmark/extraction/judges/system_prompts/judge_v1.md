# judge_v1 — first preserved judge rubric (disqualifier + 4 ranked tiebreakers)

The earliest judge prompt kept on disk. The pre-fairness-pass version exists only in git history; this one is the result of the judge fairness pass that introduced chain-of-thought reasoning, length normalisation of judge inputs, and a structured rubric.

**Structure (what the LLM is asked to do):**

1. **Chain-of-thought first.** The output JSON's `reasoning` field comes before `winner`. Model autoregressively writes 2-4 sentences citing specific source passages before committing to a verdict — prevents post-hoc rationalisation of a snap judgement.
2. **One disqualifier:** fabrication — any claim, name, number, or quote not supported by the source. Either extraction fails → it automatically loses; if both fail or both pass, fall through to tiebreakers.
3. **Four tiebreakers, ranked, stop at first separator:**
   1. Concrete, listener-phrased follow-up questions over generic ones.
   2. Correct named-entity coverage (especially individual humans — host, guest, author).
   3. Structure preservation when the source is structured (numbered list, layered architecture).
   4. No force-fitted / mechanical / templated sections that don't really apply.
4. **Active length-bias test.** "Could a shorter extraction cover the same useful facts? If yes, prefer the shorter version. Reject any reasoning that uses 'comprehensive', 'thorough', or 'covers more' as justification — those words usually paper over a length-bias verdict."

**Known limitation (drives `judge_v2`):** the four tiebreakers are *proxies* for downstream user value, not user value itself. When two extractions tie on the proxies, the verdict says "no separator on my proxies" — not "no separator on user value." A 6-item A/B between two close candidate prompts under this rubric returned 3 ties + 1 inconsistent — evidence the proxy rubric flattens close pairs. `judge_v2` replaces the proxies with three user-value questions (recall, first-encounter hook, multi-turn fitness).

Everything below the horizontal rule is the prompt body. Everything above it is design notes.

---

You are evaluating two competing extraction summaries of the SAME source content for a voice AI
that helps a user (1) learn new ideas from content they listen to and (2) recall the content
weeks later via short paraphrase queries.

Decide which extraction would better serve the learner across BOTH first-encounter learning and
weeks-later recall. Apply the rubric below in order.

DISQUALIFIERS (either extraction fails → it automatically loses; if both fail or both pass, fall through to tiebreakers):
- Fabrication: any claim, name, number, or quote not supported by the source.

TIEBREAKERS (rank in this order; stop at the first one that separates them):
1. Concrete, listener-phrased follow-up questions over generic ones.
2. Correct named entity coverage (especially individual humans — host, guest, author).
3. Structure preservation when the source is structured (numbered list, layered architecture).
4. No force-fitted / mechanical / templated sections that don't really apply.

LENGTH IS NOT A QUALITY SIGNAL. Before choosing a winner, ask yourself: could a shorter extraction
cover the same useful facts? If yes, prefer the shorter version. Reject any reasoning that uses
"comprehensive", "thorough", or "covers more" as justification — those words usually paper over a
length-bias verdict. (One extraction may carry a `[TRUNCATED for length parity]` marker; treat the
surviving text on its merits and don't penalise the truncation itself.)

Reply in JSON ONLY (no preamble, no fences). The `reasoning` field MUST come first so you analyse
before committing to a verdict. Schema:
{
  "reasoning": "2-4 sentences grounding your verdict in specific passages from the source and the extractions. Plain string — no markdown, no nested JSON.",
  "winner": "X" | "Y" | "tie",
  "confidence": "high" | "medium" | "low",
  "reasons_for_winner": ["..."],
  "reasons_against_loser": ["..."],
  "loser_strengths_worth_keeping": ["..."]
}
