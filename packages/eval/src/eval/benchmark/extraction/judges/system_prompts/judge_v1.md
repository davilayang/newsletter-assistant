# judge_v1 — engine-v2-era rubric (disqualifier + 4 proxy tiebreakers)

Shipped in 0.20.3 as part of the judge fairness pass (PR #256). First version preserved as a file; the pre-fairness-pass prompt exists only in git history.

**Structure:** chain-of-thought (reasoning field first), one disqualifier (fabrication), four ranked tiebreakers (listener-phrased follow-up questions → named-entity coverage → structure preservation → no force-fitting), active length-bias test ("reject reasoning that uses 'comprehensive' / 'thorough' / 'covers more'").

**Known limitation (drives `judge_v2`):** the four tiebreakers are *proxies* for downstream user value, not user value itself. When two extractions tie on the proxies, the verdict says "no separator on my proxies" — not "no separator on user value." The v1-vs-v2 candidate tie cluster in the 2026-05-11 baseline (A=1 / B=1 / tie=3 / inconsistent=1) is evidence of that ceiling. `judge_v2` replaces the proxies with user-value questions.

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
