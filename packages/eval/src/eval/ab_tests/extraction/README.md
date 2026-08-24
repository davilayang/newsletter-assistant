# `eval.ab_tests.extraction` — extraction-prompt decision race

## Role — decision-race

**Decision-race harness.** Run on demand when iterating on the sub-agent
extraction prompt, to pick a winner between two prompt variants before
either one ships to production. This is not a merge-blocking regression
gate (see Gate below) — it produces a comparison report a human reads to
decide which candidate graduates.

## Subject

The extraction prompt family that condenses a fetched article into the
multi-section markdown handed to the voice agent's `ChatContext`
(`packages/core/src/core/prompts/extraction/<label>.md`). Two variants —
`current` (production) vs a candidate label, or two candidates against
each other — are run over the same fixture corpus and judged head to
head.

## Axes

- **`adaptive_shape_score`** (`scorers.py`) — regex-anchored check that
  each variant produces the sections its source content supports (e.g. a
  source tagged `has_mechanism` must produce a non-empty "Mechanism,
  method, or approach:" section).
- **Topic Card quality** (`card_scorers.py`, no LLM calls) — five
  mechanical axes: `card_length_compliance_score`,
  `card_distinctness_score`, `card_specificity_score`,
  `card_tieback_concreteness_score`, and `score_hook_lengths`
  (per-attribute word count vs the response-policy's ≤8-word hook
  threshold). `combined_card_quality_score` wraps all five into one
  `CardQualityScore`, used to rank candidate cards without paying for a
  full judge pass.
- **LLM judge verdict** (`judges/`) — two judges, declared in
  `config/models.yaml`'s `judges.ab_tests.primary`/`.secondary` (currently
  `gpt-4.1` and `claude-sonnet-4-6`), compare variant A vs B pairwise. Each pair is run
  twice with A and B swapped (position randomisation); only a
  *consistent* winner (both orderings agree) counts as a win —
  same-letter-twice is scored as position bias, i.e. a tie.
  `runner.py` aggregates per-item verdicts into an `ABVerdict` with
  `a_wins` / `b_wins` / `ties` / `inconsistent` counts.

## Gate

**Hand-run, not merge-blocking.** There is no CI gate and no committed
baseline this suite asserts against — a human runs the A/B, reads the
consistent-winner tally + card-quality tables, and decides whether the
candidate prompt becomes the new production default (by changing
`EXTRACTION_NARRATIVE_PROMPT_LABEL` / `EXTRACTION_TOPIC_CARD_PROMPT_LABEL`
/ `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`, or the default in
`packages/core/src/core/config.py`). Block-on-regression means: don't
adopt a candidate that loses the consistent-winner tally or regresses
card-quality axes without a documented reason.

## Does NOT cover

- Whether the shipped `ask_about_content` answer shape is grounded —
  that is `eval.merge_gates.answer_faithfulness` (regression floor vs a
  committed `baseline.json`, a **regression-floor** surface) and
  `eval.grader_validation.statement_faithfulness` (statement-level
  fabrication/overstatement gold, a **grader-validation** surface) —
  different roles, different categories, neither lives here.
- Tool selection or response-text regressions on other prompts — that's
  `eval.merge_gates.turn_decisions`.
- DB writes, latency, or turn-shape regressions — that's
  `eval.merge_gates.run_effects`.
- Live production judging of extraction quality — this suite only runs
  against a fixed fixture corpus (`fixtures/extraction_golden.yaml`), not
  real production traffic.

## How to run

```bash
# Smoke test — 1 fixture item, OpenAI judge only (no Anthropic key needed)
uv run python -m scripts.run_extraction_eval \
    --a current --b candidate_v1 --limit 1 --no-anthropic

# Full A/B against the dev split, both judges
uv run python -m scripts.run_extraction_eval \
    --a current --b candidate_v1 --split dev

# A/B with a different judge rubric (v1 = proxy tiebreakers — disqualifier + 4
# proxy checks; v2 = user-value rubric — recall fitness, first-encounter hook,
# multi-turn fitness)
uv run python -m scripts.run_extraction_eval \
    --a v2 --b v3 --judge-prompt v2
```

Add `--verbose` to print judge reasoning fields live to stdout.

Output: pretty-printed per-item verdicts to stdout, plus two files in
`results/extraction_eval/<timestamp>_<a>_vs_<b>_judge-<v>.{json,md}`:
- `.json` — machine-readable full results for diffing across runs
  (per-item `cached_tokens` carried alongside `input_tokens` /
  `output_tokens` on both legs).
- `.md` — human-readable per-item review log (extractions + each judge's
  reasoning); skim this when validating a re-run.

**Prompt-cache discounts on re-runs.** Extract calls send an OpenAI
`prompt_cache_key` (`bench::extract::<content_id>::<prompt_label>`); the
OpenAI judge sends `bench::judge::<judge_id>::<content_id>`; the
Anthropic judge marks the `SOURCE` block with `cache_control: ephemeral`
(Anthropic keys the cache on content hash, not an explicit id). The
per-item stdout line shows `cache=NN%` per leg; the swapped-pair runner
always satisfies the N≥2 read needed for Anthropic to net positive
(first call 1.25×, subsequent 0.1×). Cache TTL is provider-side 5 min —
two consecutive runs of the same A/B within that window hit the cache;
longer gaps re-pay input tokens.

## Data

`fixtures/extraction_golden.yaml` lists `GoldenItem`s with `content_id`,
`source_key`, `split` (`dev` / `held_out` / `adversarial`), and
`expected_shape_tags` (categorical descriptors of what the source
content supports — what `adaptive_shape_score` checks against).

## Layout

```
extraction/
├── README.md
├── fixtures/
│   └── extraction_golden.yaml     GoldenItem corpus (dev / held_out / adversarial splits)
├── schema.py                      GoldenItem, ExtractionResult, JudgeVerdict, ABVerdict
├── prompts.py                     prompt loader (current, candidate_v1/v2/v3, auto-discovers *.md)
├── extract.py                     runs gpt-4.1-mini extractor over fixture content
├── scorers.py                     adaptive_shape_score (regex-anchored, shape-tag based)
├── card_scorers.py                Topic Card quality scorers — length / distinctness / specificity / tieback / hook-length + combined_card_quality_score
├── judges/
│   ├── base.py                    get_judge_system_prompt(), JUDGE_PROMPT_VERSIONS, length_normalize
│   ├── openai_judge.py            gpt-4.1 judge
│   ├── anthropic_judge.py         claude-sonnet-4-6 judge
│   └── system_prompts/            judge rubric files (markdown, design-notes header + ---)
│       ├── judge_v1.md
│       └── judge_v2.md
└── runner.py                      swapped-pair voting + per-item orchestration
```

## Where prompts live

Extraction prompts and judge system prompts are stored as **markdown
files**, so iteration is a prompt diff rather than a code diff and the
file renders cleanly in any markdown viewer.

| Prompt | File |
|---|---|
| Extraction prompts (`v0_legacy`, `v1`–`v5`, `narrative_v1`, `topic_card_v1`, `followups_v1`) | `packages/core/src/core/prompts/extraction/<label>.md` — single source of truth, shared with the agent runtime. Loaded via `core.prompts.get_prompt("extraction", label)`. The `narrative_v1` / `topic_card_v1` / `followups_v1` trio is the three-call shape that replaced the single monolithic v4; `v0_legacy`–`v5` are retained for A/B against the historical single-call path. |
| Production selection | Three Settings fields, one per call: `Settings.extraction_narrative_prompt_label` (env `EXTRACTION_NARRATIVE_PROMPT_LABEL`, default `narrative_v1`), `Settings.extraction_topic_card_prompt_label` (env `EXTRACTION_TOPIC_CARD_PROMPT_LABEL`, default `topic_card_v1`), `Settings.extraction_followups_prompt_label` (env `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`, default `followups_v1`). |
| `current` meta-label | Resolves at call time to `extraction_narrative_prompt_label` (the load-bearing tool-result call of the three). This harness A/B's full-extraction single-call prompts via `current`-vs-`<label>` — useful for testing the historical `v0_legacy`–`v5` line against itself; the three-call shape is not currently in this harness's surface. |
| Judge rubric (`v1`, `v2`, ...) | `judges/system_prompts/judge_<version>.md` |

### File format

Extraction prompt files follow the shared prompt-family convention
(markdown; design-notes header above a `---` rule, only the body below the
rule reaches the LLM; header-less files returned verbatim). That convention
is documented once, canonically, in
[`packages/core/src/core/prompts/README.md`](../../../../../core/src/core/prompts/README.md).
Judge rubric files under `judges/system_prompts/` use the same
design-notes + `---` shape.

## Adding a new prompt variant

1. Drop a new file at `packages/core/src/core/prompts/extraction/<label>.md`.
   Include a design-notes header so future maintainers know why this
   version exists.
2. `PROMPT_LABELS` and `get_prompt()` discover it automatically — no
   registry edit needed.
3. Run `--a current --b <label>` to A/B against the live production
   prompt.
4. To make it production, set the matching three-call env var
   (`EXTRACTION_NARRATIVE_PROMPT_LABEL` / `EXTRACTION_TOPIC_CARD_PROMPT_LABEL`
   / `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`) or change the default in
   `packages/core/src/core/config.py`. Each three-call sub-prompt has its
   own label — bump them independently as each call's prompt evolves.

## Adding a new judge rubric

1. Drop a new file at `judges/system_prompts/judge_vN.md`. Include a
   design-notes header explaining what changed vs the previous version.
2. The output schema (`reasoning`, `winner`, `confidence`, ...) must
   match `JudgeVerdict` in `schema.py` — Pydantic validation rejects
   anything else.
3. Run with `--judge-prompt vN`.

## Public surface

```python
from eval.ab_tests.extraction.scorers import adaptive_shape_score
from eval.ab_tests.extraction.card_scorers import (
    combined_card_quality_score,
    score_hook_lengths, HookLengthResult,
    aggregate_hook_lengths, HookLengthAggregate,
    extract_topic_card_dict,
)
from eval.ab_tests.extraction.runner import run_ab_for_item
from eval.ab_tests.extraction.schema import GoldenItem, ABVerdict
```

Rule: **this is a structured library, not a flat public API.** A new
`ab_tests` suite stays under its own subpackage; consumers import what
they need.
