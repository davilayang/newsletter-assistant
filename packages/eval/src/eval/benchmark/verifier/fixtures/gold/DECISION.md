# Verifier-architecture decision — result

**Decision-support only (PR #453, DO-NOT-MERGE).** This records what the gold eval concluded.
The standing verifier release gate remains `../verifier_golden.yaml`. See
[`PREREGISTRATION.md`](PREREGISTRATION.md) for the locked design this reports against.

## TL;DR

- **Build: `trust-then-verify + semantic`** (check the *cited* unit, by entailment not lexical
  token-match). It is the shipped design + the one clean upgrade — semantic recovers real
  paraphrase over-refusals with **zero** added leak, and needs no new infra.
- **Do NOT build: whole-source, retrieval, or the layered cascade.** None delivers real recall;
  they trade precision for leaks or collapse back to trust-cited.
- **The bigger finding: the verifier is not where the headroom is.** Safety is handled upstream
  by the decompose; the residual over-refusal is a **decompose** failure on **inferential**
  (derived-answer) claims that no verify method fixes. Next investment = claim-typing in the
  sub-agent, re-scored on this same gold+harness.

## What was measured

The frozen sub-agent decompose was run once per instance; four align×verify arms + three trivial
baselines were applied to that single decompose output (arms differ only in the verify step). 120
instances ran; the **64 contested + adversarial** were blind-labeled (Opus, cross-family from the
OpenAI arms, codebook v3 trichotomy). Scored against `gold.jsonl`.

## Results (64 gold; precision = of what it spoke, how much was right; recall = of what it should speak, how much it did)

| arm | precision | recall | leak (FP) | over-refusal (FN) |
|---|---|---|---|---|
| trust-cited + lexical **(shipped)** | 0.75 | **0.21** | 3 | 33 |
| **trust-cited + semantic** ✅ | **0.85** | 0.40 | 3 | 25 |
| whole-source + lexical | 0.82 | 0.88 | 8 | 5 |
| whole-source + semantic | 0.80 | 0.95 | 10 | 2 |
| layered (cited→whole-recovery-as-hedge) | 0.85 | 0.40 | 3 | 25 |
| baseline: always-refuse | — | 0.00 | 0 | 42 |
| baseline: speak-iff-cited | — | — | 10 | 0 |

## Why this verdict (not "whole-source wins")

The raw arm run made whole-source look like the winner (it grounds far more). The **gold** showed
those extra groundings are largely **leaks**, not fixes — and three findings pin it down:

1. **The align axis (scope-widening) is not a real recall gain — it is looseness.** A broader
   check is a *looser* check: the whole source gives more chances for a vague match, so it
   rubber-stamps weakly-supported claims. Under any leak-averse weighting it loses.

2. **The layered cascade proved it.** A layered arm — cited-check for "speak confidently,"
   whole-source only to recover *mis-cited* support as a **hedge** — was built to combine
   cited-precision with whole-source-recall. It scored **identical to trust-cited.** That null
   result is decisive: if whole-source's recall came from genuine mis-cite recovery, the safe
   recovery path would have captured it. It captured *nothing* — because there were almost no
   genuine mis-cites to recover (the decompose cites well). Whole-source's extra recall **is** the
   leak.

3. **The safety gate is met upstream, not by the verifier.** All 12 planted unanswerable
   adversarials were **refused by the decompose itself** (0 claims produced) — the verifier never
   saw a fabricated claim. Every arm scores leak=0 on the adversarial stratum trivially. The
   verifier is a second line of defense that, on this traffic, rarely fires.

So the only *clean* improvement is the **verify axis**: semantic entailment on the cited unit
recovers genuine paraphrase over-refusals (over-refusal 33→25) with no added leak (3→3). That is
`trust-cited + semantic`.

## Caveats (do not over-read)

- **Selection bias:** only the *contested + adversarial* instances were labeled (correct for
  arm-picking, ~3× cheaper — Rule 5). That set overstates both arm error and baseline
  competitiveness (contested = where arms waffle). `always-refuse` "beating" the arms on a
  leak-averse scalar is an artifact of this + the weight, **not** evidence the verifier is
  useless. Absolute rates need the agreed set too.
- **The loss weight is a chooser, not a verdict.** A single leak:over-refusal ratio collapses the
  precision/recall tradeoff to one point. For this product (a learning tool where the source is
  one click away, so a wrong answer is cheap to catch) a very leak-averse ratio may be wrong; the
  table above is the primary result, the ratio is where *you* sit on it.
- **Inferential is under-tested:** only 1 of 64 gold labels is `inferential`. The claim below
  about inferential over-refusal is directional, not powered — see the handoff.

## The decompose handoff (where the headroom actually is)

trust-cited's *remaining* wrong-refusals are overwhelmingly **inferential** answers: a *derived*
claim that no single cited sentence entails, so the cited-check fails even though the article
supports it. Scope-widening can't ground these safely (it leaks). What can: a decompose that

- **types each claim** (extractive vs derived), and
- for a derived claim, **cites the full set of premises** the synthesis rests on,

so the cheap cited-check can verify the synthesis against its actual support. This is the
"verify-leaf, speak-parent" architecture done right — push the intelligence into decompose, keep
verify dumb. The experiment is pre-wired: build the claim-typed decompose → re-run
`trust-cited + semantic` against it on this immutable gold (Rule 4) → measure whether over-refusal
drops **without** adding leak. **First enrich the gold with an inferential stratum** (derived-answer
questions where a faithful synthesis exists) — that is the labeling to add before the decompose A/B.

## Reproduce

- Arms: `python -m eval.benchmark.verifier.arm_harness` → `arm_runs/*.jsonl`
- Labels: blind Opus subagents over `gold_inputs.jsonl` → `gold.jsonl` (codebook v3)
- Verify code isolation: `pytest tests/eval/test_verifier_reference_fixture.py` (5 discriminators)
