# `eval.benchmark` — offline prompt-iteration A/B

Real-LLM × fixture-corpus × judge-graded A/B harness. Run on demand
when iterating on a prompt; the per-item verdicts + consistent-winner
aggregate gate whether a candidate prompt graduates to production.

Two suites:
- `extraction/` — the sub-agent extraction prompt that condenses fetched
  articles before they enter the voice agent's ChatContext (script-driven
  A/B workbench).
- `verifier/` — offline **baseline harness** for the `ask_about_content`
  in-tool grounding verifier's lexical check (pytest-driven, `poe
  test-verifier`; not an A/B). `ask_about_content` is observe-only, so
  nothing live gates on this anymore — it reports precision/recall (both
  directions report-only) so a future semantic verifier can be raced against
  the lexical baseline. See `verifier/README.md`.
- `answer_faithfulness/` — the **standing regression floor for the shipped
  `ask_about_content` answer shape**, on a 31-item gold set. One subject: the
  production `ContentAnswer` schema (claims declared before `rendered_answer`, so
  under strict `json_schema` decoding the model commits cited claims before
  writing the spoken narrative — grounding-by-construction). Scored through the
  same seam prod uses (`grounding.compose_answer_instruction` +
  `build_citable_units`), no prompt fork. Two deterministic axes run
  offline-from-codebase (needs only the OpenAI key to run the sub-agent, no
  external judge): a regex `cite_leak` check for spoken `[i]` citation markers,
  and `index_correctness` — whether cited unit indices cover the gold
  `must_cover` facts. A third axis (`must_recall` / `on_question` / `over_refuse`
  / `flags_boundary` / narrative `leak`) is scored by a cross-family subagent
  jury run by hand (not in code) against `jury.build_labeling_packet`, then
  merged in via `runner.merge_verdicts`. **`must_recall` is scored per-fact**:
  the packet numbers the load-bearing `must_cover` facts and the jury marks each
  present/absent (`facts_present`); `jury.must_recall_from_facts` computes the
  fraction — this replaced an earlier holistic float that two cross-family jurors
  scored inconsistently (calibration 0.60 → 0.90). `run_and_score_deterministic`
  is the only function that calls the OpenAI API; `merge_verdicts`, `report`, and
  `check_regression` are pure and unit-tested
  (`tests/eval/test_answer_faithfulness_gold.py`). **Gate:** `uv run poe
  test-answer-faithfulness` asserts the deterministic axes against a committed
  `baseline.json` (via `check_regression`, env-skips without `.env.eval`); the
  full `acceptable` floor needs the hand-run jury and stays a documented manual
  pass. `uv run python -m eval.benchmark.answer_faithfulness.runner` records the
  baseline + dumps `runs/outputs.jsonl` + `runs/packets.jsonl` (gitignored run
  artifacts) for the jury pass. `hand_verdicts.jsonl` is the jury-reliability
  calibration corpus (validates the jury against human labels), not the live
  subject.
- `claim_faithfulness/` — the **claim-level companion gold** to
  `answer_faithfulness/`. Where the answer gold's `must_cover` floor catches
  content the answer *missed*, this gold catches content the answer
  *fabricated / overstated*, labelling each individually emitted claim ternary
  `ground` / `hedge` / `reject` against the numbered source. 100 hand-labelled
  claims — harvested from real arm runs (neg-polarity / synthesis / extractive
  strata) plus an Opus-constructed controlled half that guarantees 6-type leap
  coverage — labelled by a blind cross-family (Fable) subagent jury with human
  adjudication on every `reject` + negative-polarity claim. **Report-only
  calibration tooling**: it validates the blind judge against construction
  intent (κ=0.73) and gates nothing live; the committed `fixtures/screen_gold.jsonl`
  is what a future derived-claim verify-method decision race will assert
  against. Deterministic strata tagging (`harvest.stratum_tags`) and the κ
  computation are pure/offline; the labeling flow is hand-run (no in-code judge —
  a same-family judge self-prefers). Unit tests:
  `tests/eval/test_claim_faithfulness_gold.py`. See `claim_faithfulness/README.md`.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a real session after it ends | `post_session` |
| Catch a pre-merge regression on tool selection or response text | `llm_probe` |
| Catch a pre-merge regression on DB writes / latency / turn shape | `agent_session` |
| **Compare prompt A vs prompt B on a held-out corpus** | `benchmark` |
| Re-run one production turn through prompt / policy variants | `replay` |

## Layout

```
benchmark/
├── README.md
├── _common.py                              load_source + load_golden (shared across suites)
├── verifier/                               grounding-verifier offline baseline harness — see verifier/README.md
├── answer_faithfulness/                    single-subject regression floor for the shipped answer shape (deterministic axes gated vs baseline.json, narrative axis merged from a hand/subagent jury)
│   ├── fixtures/                           gold.jsonl, cases.jsonl, hand_verdicts.jsonl (jury calibration set), README.md (codebook)
│   ├── baseline.json                       committed deterministic floor the shim asserts against (recorded from first shipped-shape run)
│   ├── schema.py                           GoldItem, Case, ItemOutput, NarrativeVerdict, acceptable()
│   ├── scorers.py                          cite_leak, hygiene (dangling/uncited/coverage), index_correctness
│   ├── arms.py                             run_shipped — the single shipped subject, scored via compose_answer_instruction
│   ├── jury.py                             build_labeling_packet, must_recall_from_facts, calibration_split, calibration_agreement (hand-run jury tooling)
│   └── runner.py                           run_and_score_deterministic (API), merge_verdicts / report / check_regression (pure)
├── claim_faithfulness/                     claim-level companion gold (fabrication/overstatement) — report-only calibration tooling, see claim_faithfulness/README.md
│   ├── fixtures/                           pilot_* + screen_* claims/gold/intended jsonl (100-claim ternary gold + codebook README)
│   ├── schema.py                           HarvestedClaim, ClaimVerdict
│   ├── harvest.py                          explode arm-run claims → per-claim rows + stratum_tags (pure)
│   └── label_io.py                         blind labeling-packet builder, ternary loaders, Cohen's κ agreement
└── extraction/
    ├── fixtures/
    │   └── extraction_golden.yaml          GoldenItem corpus (dev / held_out / adversarial splits)
    ├── schema.py                           GoldenItem, ExtractionResult, JudgeVerdict, ABVerdict
    ├── prompts.py                          prompt loader (current, candidate_v1/v2/v3, auto-discovers *.md)
    ├── extract.py                          runs gpt-4.1-mini extractor over fixture content
    ├── scorers.py                          adaptive_shape_score (regex-anchored, shape-tag based)
    ├── card_scorers.py                     Topic Card quality scorers — length / distinctness / specificity / tieback / hook-length + combined_card_quality_score
    ├── judges/
    │   ├── base.py                         get_judge_system_prompt(), JUDGE_PROMPT_VERSIONS, length_normalize
    │   ├── openai_judge.py                 gpt-4.1 judge
    │   ├── anthropic_judge.py              claude-sonnet-4-6 judge
    │   └── system_prompts/                 judge rubric files (markdown, design-notes header + ---)
    │       ├── judge_v1.md
    │       └── judge_v2.md
    └── runner.py                           swapped-pair voting + per-item orchestration
```

## Pipeline

1. **Fixture** — `fixtures/extraction_golden.yaml` lists `GoldenItem`s
   with `content_id`, `source_key`, `split`
   (`dev` / `held_out` / `adversarial`), and `expected_shape_tags`
   (categorical descriptors of what the source supports).
2. **Extract** — for each item, run both prompt variants A and B
   against the same source content via `gpt-4.1-mini` at T=0.3
   (mirrors production).
3. **Score** — `adaptive_shape_score` checks that each variant
   produces sections matching the source's shape tags (e.g.
   `has_mechanism` → "Mechanism, method, or approach:" with non-empty
   content). `card_scorers` adds five mechanical Topic Card quality
   axes: `card_length_compliance_score`, `card_distinctness_score`,
   `card_specificity_score`, `card_tieback_concreteness_score`, and
   `score_hook_lengths` (per-attribute word count vs the ≤8-word
   response-policy hook threshold), plus a
   `combined_card_quality_score` wrapper returning a
   `CardQualityScore` — no LLM calls, used to rank candidate cards
   without paying for full replay runs. After the consistent-winner
   aggregate, the CLI prints a HOOK LENGTH table and persists
   `aggregate.hook_lengths.{a,b}.{attr: {n, median, pass_rate, threshold}}`
   in the JSON dump.
4. **Judge** — two LLM judges (`gpt-4.1`, `claude-sonnet-4-6`)
   compare X vs Y. Position randomisation: each pair is run twice
   with X and Y swapped. Only consistent winners (both orderings
   agree) count; same-letter-twice = position bias = tie.
5. **Aggregate** — per-item verdicts → `ABVerdict` with `a_wins`,
   `b_wins`, `ties`, `inconsistent` counts.

## Running

```bash
# Smoke test — 1 fixture item, OpenAI judge only (no Anthropic key needed)
uv run python -m scripts.run_extraction_eval \
    --a current --b candidate_v1 --limit 1 --no-anthropic

# Full A/B against the dev split, both judges
uv run python -m scripts.run_extraction_eval \
    --a current --b candidate_v1 --split dev

# A/B with a different judge rubric (v1 = proxy tiebreakers — disqualifier + 4 proxy checks;
# v2 = user-value rubric — recall fitness, first-encounter hook, multi-turn fitness)
uv run python -m scripts.run_extraction_eval \
    --a v2 --b v3 --judge-prompt v2
```

Output: pretty-printed per-item verdicts to stdout, plus two files
in `results/extraction_eval/<timestamp>_<a>_vs_<b>_judge-<v>.{json,md}`:
- `.json` — machine-readable full results for diffing across runs
  (per-item `cached_tokens` carried alongside `input_tokens` /
  `output_tokens` on both legs).
- `.md` — human-readable per-item review log (extractions + each
  judge's reasoning); skim this when validating a re-run.

Add `--verbose` to print judge reasoning fields live to stdout.

**Prompt-cache discounts on re-runs.** Extract calls send an OpenAI
`prompt_cache_key`
(`bench::extract::<content_id>::<prompt_label>`); the OpenAI judge
sends `bench::judge::<judge_id>::<content_id>`; the Anthropic judge
marks the `SOURCE` block with `cache_control: ephemeral` (anthropic
keys the cache on content hash, not an explicit id). The per-item
stdout line shows `cache=NN%` per leg; the swapped-pair runner
always satisfies the N≥2 read needed for Anthropic to net positive
(first call 1.25×, subsequent 0.1×). Cache TTL is provider-side 5
min — two consecutive runs of the same A/B within that window hit
the cache; longer gaps re-pay input tokens.

## Public surface

```python
# benchmark internals are imported directly — no root re-export
from eval.benchmark.extraction.scorers import adaptive_shape_score
from eval.benchmark.extraction.card_scorers import (
    combined_card_quality_score,
    score_hook_lengths, HookLengthResult,
    aggregate_hook_lengths, HookLengthAggregate,
    extract_topic_card_dict,
)
from eval.benchmark.extraction.runner import run_ab_for_item
from eval.benchmark.extraction.schema import GoldenItem, ABVerdict
```

Rule: **benchmark is a structured library, not a flat public API.**
A new suite stays under its own subpackage; consumers import what
they need.

## Where prompts live

Extraction prompts and judge system prompts are stored as **markdown
files**, so iteration is a prompt diff rather than a code diff and
the file renders cleanly in any markdown viewer.

| Prompt | File |
|---|---|
| Extraction prompts (`v0_legacy`, `v1`–`v5`, `narrative_v1`, `topic_card_v1`, `followups_v1`) | `packages/core/src/core/prompts/extraction/<label>.md` — single source of truth, shared with the agent runtime. Loaded via `core.prompts.get_prompt("extraction", label)`. The `narrative_v1` / `topic_card_v1` / `followups_v1` trio is the three-call shape that replaced the single monolithic v4; `v0_legacy`–`v5` are retained for benchmark A/B against the historical single-call path. |
| Production selection | Three Settings fields, one per call: `Settings.extraction_narrative_prompt_label` (env `EXTRACTION_NARRATIVE_PROMPT_LABEL`, default `narrative_v1`), `Settings.extraction_topic_card_prompt_label` (env `EXTRACTION_TOPIC_CARD_PROMPT_LABEL`, default `topic_card_v1`), `Settings.extraction_followups_prompt_label` (env `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`, default `followups_v1`). |
| `current` meta-label | Resolves at call time to `extraction_narrative_prompt_label` (the load-bearing tool-result call of the three). The benchmark A/B harness A/B's full-extraction single-call prompts via `current`-vs-`<label>` — useful for testing the historical `v0_legacy`–`v5` line against itself; the three-call shape is not currently in the benchmark surface. |
| Judge rubric (`v1`, `v2`, ...) | `judges/system_prompts/judge_<version>.md` |

### File format: design notes + horizontal rule + prompt body

Each prompt file is markdown. A header section at the top documents
WHY this version exists (which findings it implements, what it
changed against the previous version, baseline results). A `---`
horizontal rule separates the notes from the prompt body. **Only
content below the rule reaches the LLM** — the loader strips
everything above it.

A header-less file (no `\n---\n` separator) is returned verbatim —
useful when authoring a new prompt as plain text first.

## Adding a new prompt variant

1. Drop a new file at
   `packages/core/src/core/prompts/extraction/<label>.md`. Include a
   design-notes header so future maintainers know why this version
   exists.
2. `PROMPT_LABELS` and `get_prompt()` discover it automatically — no
   registry edit needed.
3. Run `--a current --b <label>` to A/B against the live production
   prompt.
4. To make it production, set the matching three-call env var
   (`EXTRACTION_NARRATIVE_PROMPT_LABEL` /
   `EXTRACTION_TOPIC_CARD_PROMPT_LABEL` /
   `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`) or change the default in
   `packages/core/src/core/config.py`. Each three-call sub-prompt has
   its own label — bump them independently as each call's prompt
   evolves.

## Adding a new judge rubric

1. Drop a new file at
   `judges/system_prompts/judge_vN.md`. Include a design-notes
   header explaining what changed vs the previous version.
2. The output schema (`reasoning`, `winner`, `confidence`, ...) must
   match `JudgeVerdict` in `schema.py` — Pydantic validation rejects
   anything else.
3. Run with `--judge-prompt vN`.

## Adding a new benchmark suite

The `extraction/` pattern transfers: create a sibling package (e.g.
`summary/`, `routing/`) with the same shape — `schema.py`,
`prompts.py`, `extract.py` (or your variant runner), `scorers.py`
(+ additional scorer modules like `card_scorers.py` for orthogonal
axes), `judges/`, `runner.py`. The fixture lives under
`fixtures/<suite>_golden.yaml` (or split YAMLs) inside the new
subpackage — co-located with the runner, per the consistency
contract. The CLI lives under `scripts/`.
