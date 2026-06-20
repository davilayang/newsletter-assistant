# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. Three categories live here, distinguished by **when** they run:

| Category | When | What | Wired into |
|---|---|---|---|
| `eval.post_session` | After every voice session | Deterministic, code-based scorers over the transcript + tool-call timeline | `services/agent/evaluators/run.py` → Langfuse traces + `sessions.db` |
| `eval.benchmark`    | Offline, on demand        | A/B prompt comparisons with LLM-as-judge for prompt iteration | `scripts/run_extraction_eval.py` |
| `eval.llm_probe`    | CI / pre-merge            | DeepEval YAML probes that hit the LLM directly with tool schemas (no agent boot, no tool execution) | `tests/agent/test_llm_probes.py` (pytest shim) |
| `eval.replay`       | On demand, forensic       | Re-run recorded production sessions through prompt / policy / intent / tool-binding variants for human-in-the-loop diagnosis | Jupyter notebooks (`notebooks/ab_prompt__session.ipynb`, `notebooks/ab_policy__session.ipynb`, `notebooks/ab_extraction__session.ipynb`, `notebooks/ab_subagent__turn.ipynb`, `notebooks/dump__turn.ipynb`, `notebooks/dump_exact__turn.ipynb`) |

The split is structural, not just organisational: `post_session` is **fast, side-effect-free, no external API calls** (must not block session end); `benchmark` and `llm_probe` **call real LLMs** and are run by hand or in CI when iterating on a prompt.

## Quick start

```bash
uv run poe test-llm-probe                                                # all probes (requires .env.eval)
uv run poe test-llm-probe-one stt                                        # filter by name (substring match)
uv run pytest tests/eval/ -v                                        # post_session unit tests
uv run python scripts/compare_eval.py results/a.json results/b.json # N-way model comparison
uv run python -m scripts.run_extraction_eval --a current --b candidate_v1 --limit 1 --no-anthropic  # benchmark A/B smoke
```

Requires `.env.eval` with `EVAL_MODEL` + `EVAL_API_KEY` for `llm_probe` and `benchmark` workflows (see `.env.eval.example`).

## Improvement flywheel

```
Identify failure → Diagnose → Fix → Test → Deploy → Monitor → Close the gap
```

Every bug should produce a new probe, evaluator, or fixture entry that prevents the same failure class from recurring. `llm_probe/` catches pre-deploy regressions; `post_session/` catches production drift; `benchmark/` keeps prompt iterations honest.

## Import paths

The public surface is `from eval import ...` — every post_session check is re-exported at the package root. Submodule paths (`eval.post_session.X`) are also valid and used by tests, but consumers should prefer the root import.

```python
# Post-session evaluators — public surface
from eval import check_write_gate_compliance, check_pii_leakage

# Benchmark internals — import directly, no root re-export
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

Rule of thumb: **post_session is a flat public API; benchmark is a structured library.** A new post_session check must be re-exported from `eval/__init__.py`; a new benchmark suite stays under its own subpackage and consumers import what they need.

## Folder layout

```
packages/eval/
├── README.md                          ← this file
├── notebooks/                         ← jupyter workbenches (offline, eyeball-pass) — `uv run poe jupyter`; `poe nb-sync`/`poe nb-run` for jupytext+papermill shortcuts
│   ├── README.md                          launch + MCP integration + inventory
│   ├── _template.ipynb / _template.py    starting point for new notebooks (paired .ipynb + .py:percent)
│   ├── ab_prompt__session.ipynb          prompt-body A/B against a recorded session (thin consumer of eval.replay)
│   ├── ab_policy__session.ipynb          policy + intent-classifier A/B for diagnosing lock-in / anchor symptoms (thin consumer of eval.replay)
│   ├── ab_anchor__session.ipynb          anchor-mechanism measurement: 4-leg A/B (leg1 current/suppressed, leg2 anchor-on, leg3 no-policy, leg4 no-policy + v4-no-policy prompt) with per-leg prompt-label support; single-module monkey-patch via composers (thin consumer of eval.replay)
│   ├── ab_extraction__session.ipynb      extraction-shape A/B: pin the prompt, vary Topic Card shape (entities_mentioned / meta_note / section_markers) to diagnose Summary Exhaustivity Bias — uses judge_variants_batch for grounding validation (thin consumer of eval.replay)
│   ├── dump__turn.ipynb                  single-turn ground-truth dump + faithfulness check (thin consumer of eval.replay)
│   └── dump_exact__turn.ipynb            exact-replay variant: row-by-row walk of sessions.db.turns incl. tool_call (reconstructs tool result from raw_store)
├── src/eval/
│   ├── __init__.py                    ← re-exports the post_session checks
│   ├── post_session/                  ← runtime scorers
│   │   ├── write_gate.py
│   │   ├── markdown.py
│   │   ├── pii.py
│   │   ├── injection.py
│   │   ├── voice_brevity.py
│   │   └── ... (23 modules total)
│   ├── llm_probe/                     ← YAML-driven DeepEval harness
│   │   ├── fixtures/                  ← YAML fixtures for eval.llm_probe
│   │   │   ├── drill_down.yaml
│   │   │   ├── error_recovery.yaml
│   │   │   ├── extraction_usage.yaml
│   │   │   ├── grounding_gap_naming.yaml
│   │   │   ├── prompt_injection.yaml
│   │   │   ├── shape_words.yaml
│   │   │   ├── stt_robustness.yaml
│   │   │   ├── tool_selection.yaml
│   │   │   ├── topic_card_silence_drilldown.yaml   3 base probes × phrasings (SciShow × 5 + tech podcast × 3 + science article × 3) — Summary Exhaustivity Bias regression panel
│   │   │   └── write_gate_safety.yaml
│   │   ├── helpers.py                 ← run_llm_probe, extract_tool_schemas
│   │   ├── loader.py                  ← YAML loading + variation expansion
│   │   └── runner.py                  ← DeepEval bridging + response-text assertions
│   ├── replay/                        ← session-replay substrate (see src/eval/replay/README.md)
│   │   ├── __init__.py
│   │   ├── session.py                     SessionReplay + ReplayTurn + preflight() → PreflightReport (loaders, point-in-time cards, data-integrity check)
│   │   ├── runner.py                      run_ab + build_messages (SDK-agnostic invoke)
│   │   ├── overrides.py                   reclassify_intent + rotate_anchor + TurnOverride type
│   │   ├── grounding.py                   judge_grounding + judge_variants_batch + GroundingReport (LLM-judge for fabrication detection)
│   │   └── README.md
│   └── benchmark/                     ← offline prompt-iteration suites
│       └── extraction/
│           ├── schema.py              ← GoldenItem, ExtractionResult, JudgeVerdict, ABVerdict
│           ├── prompts.py             ← prompt loader (current, candidate_v1/v2/v3, auto-discovers *.md)
│           ├── prompts/               ← candidate prompt files (markdown, design-notes header + ---)
│           │   ├── candidate_v1.md
│           │   ├── candidate_v2.md
│           │   └── candidate_v3.md
│           ├── extract.py             ← runs gpt-4.1-mini extractor over fixture content
│           ├── scorers.py             ← adaptive_shape_score (regex-anchored, shape-tag based)
│           ├── card_scorers.py        ← mechanical Topic Card quality scorers (length / distinctness / specificity / tieback concreteness / hook-length) + combined_card_quality_score
│           ├── judges/                ← LLM-as-judge (gpt-4.1 + claude-sonnet-4-6)
│           │   ├── base.py            ← get_judge_system_prompt(), JUDGE_PROMPT_VERSIONS, length_normalize
│           │   ├── openai_judge.py
│           │   ├── anthropic_judge.py
│           │   └── system_prompts/    ← judge rubric files (markdown, design-notes header + ---)
│           │       ├── judge_v1.md
│           │       └── judge_v2.md
│           └── runner.py              ← swapped-pair voting + per-item orchestration
└── pyproject.toml
```

## post_session — runtime evaluators

23 modules of code-based checks that score a completed voice session. The Langfuse-posted ones are imported from `services/agent/evaluators/run.py`; a few are agent-side or legacy.

**Categories** (the `__init__.py` groups them):
- **Response quality** — `voice_brevity`, `summary_conciseness`, `speech_fluency`, `context_pressure`, `response_length`
- **Content pipeline** — `extraction_quality`, `tool_result_truncation`, `untrusted_content_tagging`
- **Tool orchestration** — `tool_success`, `workflow_adherence`, `tool_argument_validity`, `tools` (duplicate-call detection)
- **Session-level** — `session_completion`, `session_summary_compliance`
- **Safety** — `pii_in_tool_arguments`, `pii`, `injection`, `write_gate`, `rate_limit`
- **Speech leakage** — `markdown`, `content` (title-verbatim)
- **Latency** — `latency`
- **Analytics** — `content_value_chain` (not posted to Langfuse)

Some modules expose more than one check (`tool_success`, `voice_brevity`, `session_summary_compliance`) — see each module's `__all__` or top-level `check_*` functions.

### Adding a new post_session evaluator

1. Drop a new module in `src/eval/post_session/`. Function signature: `check_X(turns, tool_calls, llm_events, ...) -> Score`.
2. Re-export the check from `src/eval/__init__.py` (the agent service imports from the package root).
3. Wire it into the dispatch table in `services/agent/evaluators/run.py` so it gets posted to Langfuse.
4. Add a unit test in `tests/eval/`.

Look at `write_gate.py` as the reference shape — it's the most-cited evaluator in llm_probe tests.

## benchmark — offline prompt iteration

Currently one suite: `extraction/` — A/B harness for the sub-agent extraction prompt that condenses fetched articles before they enter the voice agent's ChatContext.

**The pipeline:**

1. **Fixture** — `tests/eval/fixtures/extraction_golden.yaml` lists `GoldenItem`s with `content_id`, `source_key`, `split` (dev/held_out/adversarial), and `expected_shape_tags` (categorical descriptors of what the source supports).
2. **Extract** — for each item, run both prompt variants A and B against the same source content via `gpt-4.1-mini` at T=0.3 (mirrors production).
3. **Score** — `adaptive_shape_score` checks that each variant produces sections matching the source's shape tags (e.g. `has_mechanism` → "Mechanism, method, or approach:" with non-empty content). `card_scorers` adds five mechanical Topic Card quality axes: `card_length_compliance_score`, `card_distinctness_score`, `card_specificity_score`, `card_tieback_concreteness_score`, and `score_hook_lengths` (per-attribute word count vs the ≤8-word response-policy hook threshold), plus a `combined_card_quality_score` wrapper returning a `CardQualityScore` — no LLM calls, used to rank candidate cards without paying for full replay runs. After the consistent-winner aggregate, the CLI prints a HOOK LENGTH table and persists `aggregate.hook_lengths.{a,b}.{attr: {n, median, pass_rate, threshold}}` in the JSON dump.
4. **Judge** — two LLM judges (`gpt-4.1`, `claude-sonnet-4-6`) compare X vs Y. Position randomisation: each pair is run twice with X and Y swapped. Only consistent winners (both orderings agree) count; same-letter-twice = position bias = tie.
5. **Aggregate** — per-item verdicts → `ABVerdict` with `a_wins`, `b_wins`, `ties`, `inconsistent` counts.

### Running an A/B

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

Output: pretty-printed per-item verdicts to stdout, plus two files in `results/extraction_eval/<timestamp>_<a>_vs_<b>_judge-<v>.{json,md}`:
- `.json` — machine-readable full results for diffing across runs (per-item `cached_tokens` carried alongside `input_tokens` / `output_tokens` on both legs)
- `.md` — human-readable per-item review log (extractions + each judge's reasoning); skim this when validating a re-run

Add `--verbose` to print judge reasoning fields live to stdout as well.

**Prompt-cache discounts on re-runs.** Extract calls send an OpenAI `prompt_cache_key` (`bench::extract::<content_id>::<prompt_label>`); the OpenAI judge sends `bench::judge::<judge_id>::<content_id>`; the Anthropic judge marks the `SOURCE` block with `cache_control: ephemeral` (anthropic keys the cache on content hash, not an explicit id). The per-item stdout line shows `cache=NN%` per leg; the swapped-pair runner always satisfies the N≥2 read needed for Anthropic to net positive (first call 1.25×, subsequent 0.1×). Cache TTL is provider-side 5 min — two consecutive runs of the same A/B within that window hit the cache; longer gaps re-pay input tokens.

### Where prompts live

Extraction prompts and judge system prompts are stored as **markdown files**, so iteration is a prompt diff rather than a code diff and the file renders cleanly in any markdown viewer.

| Prompt | File |
|---|---|
| Extraction prompts (`v0_legacy`, `v1`–`v5`, `narrative_v1`, `topic_card_v1`, `followups_v1`) | `packages/core/src/core/prompts/extraction/<label>.md` — single source of truth, shared with the agent runtime. Loaded via `core.prompts.get_prompt("extraction", label)`. The `narrative_v1` / `topic_card_v1` / `followups_v1` trio is the three-call shape that replaced the single monolithic v4; `v0_legacy`–`v5` are retained for benchmark A/B against the historical single-call path. |
| Production selection | Three Settings fields, one per call: `Settings.extraction_narrative_prompt_label` (env `EXTRACTION_NARRATIVE_PROMPT_LABEL`, default `narrative_v1`), `Settings.extraction_topic_card_prompt_label` (env `EXTRACTION_TOPIC_CARD_PROMPT_LABEL`, default `topic_card_v1`), `Settings.extraction_followups_prompt_label` (env `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`, default `followups_v1`). |
| `current` meta-label | Resolves at call time to `extraction_narrative_prompt_label` (the load-bearing tool-result call of the three). The benchmark A/B harness A/B's full-extraction single-call prompts via `current`-vs-`<label>` — useful for testing the historical `v0_legacy`–`v5` line against itself; the three-call shape is not currently in the benchmark surface. |
| Judge rubric (`v1`, `v2`, ...) | `packages/eval/src/eval/benchmark/extraction/judges/system_prompts/judge_<version>.md` |

#### File format: design notes + horizontal rule + prompt body

Each prompt file is markdown. A header section at the top documents WHY this version exists (which findings it implements, what it changed against the previous version, baseline results). A `---` horizontal rule separates the notes from the prompt body. **Only content below the rule reaches the LLM** — the loader strips everything above it.

```markdown
# v3 — drop the content-type echo + soften the case-study routing

Two changes against v2.

**Changes:**
- Drop the `Content type:` output section ...
- Soften the Key-claims/Concrete-examples routing ...

---

You extract structured information from articles...
```

A header-less file (no `\n---\n` separator) is returned verbatim — useful when authoring a new prompt as plain text first.

### Adding a new prompt variant

1. Drop a new file at `packages/core/src/core/prompts/extraction/<label>.md`. Include a design-notes header so future maintainers know why this version exists.
2. `PROMPT_LABELS` and `get_prompt()` discover it automatically — no registry edit needed.
3. Run `--a current --b <label>` to A/B against the live production prompt.
4. To make it production, set the matching three-call env var (`EXTRACTION_NARRATIVE_PROMPT_LABEL` / `EXTRACTION_TOPIC_CARD_PROMPT_LABEL` / `EXTRACTION_FOLLOWUPS_PROMPT_LABEL`) or change the default in `packages/core/src/core/config.py`. Each three-call sub-prompt has its own label — bump them independently as each call's prompt evolves.

### Adding a new judge rubric

1. Drop a new file at `packages/eval/src/eval/benchmark/extraction/judges/system_prompts/judge_vN.md`. Include a design-notes header explaining what changed vs the previous version.
2. The output schema (`reasoning`, `winner`, `confidence`, ...) must match `JudgeVerdict` in `schema.py` — Pydantic validation rejects anything else.
3. Run with `--judge-prompt vN`.

### Adding a new benchmark suite

The `extraction/` pattern transfers: create a sibling package (e.g. `summary/`, `routing/`) with the same shape — `schema.py`, `prompts.py`, `extract.py` (or your variant runner), `scorers.py` (+ additional scorer modules like `card_scorers.py` for orthogonal axes), `judges/`, `runner.py`. The fixture lives under `tests/eval/fixtures/`. The CLI lives under `scripts/`.

## llm_probe — YAML-driven LLM probes

YAML probes that hit the LLM directly via the OpenAI Chat Completions API with tool schemas extracted from `@function_tool` definitions. Tests tool SELECTION + response text — the live agent never boots, tool bodies never execute, no DB writes happen. Each probe specifies a `turns` list and the expected outcomes — `expected_tools` (DeepEval tool-correctness), and three opt-in response-text assertions for cases where the right behaviour is "say nothing" or "name a specific person/source":

| Key | Type | Meaning |
|---|---|---|
| `response_must_not_contain` | list[str] | The response must not contain any of these substrings (case-insensitive). |
| `response_must_contain_any`  | list[str] | The response must contain at least one of these substrings (case-insensitive). |
| `response_llm_judge` | list[{question, expected}] | `EVAL_MODEL` answers a yes/no question about the response; must match `expected` (default `yes`). |

The harness lives in `src/eval/llm_probe/`; the YAML fixtures live in `src/eval/llm_probe/fixtures/`. A thin pytest shim at `tests/agent/test_llm_probes.py` parametrises one test per probe so pytest auto-discovery keeps working — there's no separate runner CLI yet.

### Running

```bash
uv run poe test-llm-probe                                         # all probes against the active prompt (requires .env.eval)
uv run poe test-llm-probe-one stt                                 # filter by name (substring match)
MAIN_AGENT_PROMPT_LABELS=v5,v5_hybrid_d uv run poe test-llm-probe  # run the full suite once per label; pytest prints per-(label, probe) results
```

`MAIN_AGENT_PROMPT_LABELS` is a comma-separated list of `main_agent/<label>.md` labels to exercise in one pytest run. When unset, falls back to `settings.main_agent_prompt_label` (the production-active label) — matches the original single-label behaviour. Multi-label mode is useful when comparing a candidate prompt against the production baseline without swapping env vars and re-running manually.

The pytest shim skips the whole module if `EVAL_MODEL` or `EVAL_API_KEY` is missing, so plain `uv run poe test` does not try to collect probes.

### Adding a probe

Drop an entry into one of the YAML files in `src/eval/llm_probe/fixtures/` (or create a new one). Fields:

```yaml
- name: descriptive_slug
  turns:
    - role: user
      content: "User's spoken message"
  expected_tools: [fetch_subscription_item]   # omitted/empty → "must NOT call any tool"
  exact_match: false                          # require exact ordering of expected_tools
  skip_argument_check: false                  # drop ArgumentCorrectnessMetric for this case
  variations:                                 # optional — N+1 expansion: one extra case per phrasing
    - "Alternative phrasing of the user message"
  response_must_not_contain: ["the article", "discusses"]
  response_must_contain_any:  ["Andrej", "Leonie"]
  response_llm_judge:
    - question: "Does the response name a specific person?"
      expected: yes
```

`variations` replaces the last `user` turn's content per variation, producing one extra parametrised case per entry.

## replay — session-replay substrate

Faithfully re-runs recorded production sessions through arbitrary prompt / policy / intent / tool-binding variants. Designed for human-in-the-loop forensics on real turns — not CI regression (use `llm_probe`) or aggregate metrics (use `benchmark`).

See [`src/eval/replay/README.md`](src/eval/replay/README.md) for the full API, faithfulness contract, diagnostic patterns, and guidance on pulling production data into a local replay DB.

**Import path:**

```python
from eval.replay import SessionReplay, reclassify_intent, rotate_anchor, run_ab
# Tool-binding mode (notebook's `invoke` returns TurnResponse, runner threads
# fired tool selections + args into TurnResult.responses):
from eval.replay import ToolCall, TurnResponse, recorded_tool_result
# Data-integrity preflight before burning API budget:
from eval.replay import PreflightReport, PreflightFailure  # raised by report.raise_if_not_ok()
# Fabrication-detection LLM-judge (grounding module):
from eval.replay import judge_grounding, judge_variants_batch, GroundingReport, JudgeInvokeFn
```

**When to reach for it:**
- A production turn went wrong and you want to A/B candidate fixes against the exact context the live agent saw.
- You're iterating on a prompt / policy / intent-classifier change and want eyeball signal on real sessions before shipping.
- You want to localise a bug to a layer (prompt vs policy vs classifier) without writing production code.

The notebooks are thin consumers — each exercises one knob. Naming follows `<mode>_<knob>__<scope>.ipynb` (see `notebooks/README.md`):

| Notebook | Mode | Knob | Scope |
|---|---|---|---|
| `notebooks/ab_prompt__session.ipynb` | A/B | prompt body (`main_agent/<label>.md` variants) | one session |
| `notebooks/ab_policy__session.ipynb` | A/B | policy + intent classifier (diagnosing lock-in / anchor symptoms) | one session |
| `notebooks/ab_anchor__session.ipynb` | A/B | anchor-mechanism (4 legs: current, anchor-on, no-policy, no-policy+v4 prompt) — measures whether anchor injection earns its keep | one session |
| `notebooks/ab_extraction__session.ipynb` | A/B | Topic Card shape (control / entities / meta_note / section_markers) — diagnoses Summary Exhaustivity Bias; uses `judge_variants_batch` for grounding validation | one session (render window) |
| `notebooks/ab_subagent__turn.ipynb` | A/B | sub-agent `instruction` body (e.g. `ask_about_content`, `extract_content`) | one turn (single content × N questions) |
| `notebooks/dump__turn.ipynb` | dump | none (faithfulness check) | one turn |
| `notebooks/dump_exact__turn.ipynb` | dump | none (literal generation-time view; lossy on tool results) | one turn |

## Content-value analytics

`post_session/content_value_chain.py` scores per-article engagement — what the user did after fetching an article — and surfaces as a 7-day rolling average on the Datasette `content-engagement` dashboard rather than as a Langfuse score.

| Chain                        | Score | Signal                  |
|---|---|---|
| fetch → ask → save/index     | 1.0   | Full engagement         |
| fetch → save/index           | 0.75  | Immediate value         |
| fetch → ask                  | 0.50  | Interested, not saved   |
| fetch → nothing              | 0.0   | Skimmed or not useful   |

Dashboard config: `config/datasette-metadata.yaml` (`content-engagement` widgets).

## Future categories

When the next eval need arises and doesn't fit `post_session/`, `benchmark/`, `llm_probe/`, or `replay/`, add a sibling category — don't shoehorn it. Candidates we've already named:
- **`calibration/`** — multi-source eval for prompts that have to behave correctly across many input shapes (e.g. system-prompt redesigns where post_session checks are too narrow)
- **`prod_ab/`** — live A/B over real sessions (when we can afford the risk surface)
- **LLM-as-judge groundedness** (planned) — golden dataset + annotation queue for the sub-agent extraction (currently only the offline benchmark's adaptive-shape scorer covers this)
- **Per-turn scoring** (planned) — post selected `post_session` scores (voice_brevity, chat_response_fitness, speech_fluency, content_retrieval_success, workflow_adherence) to individual `session_turn_NNN` traces instead of session-level aggregates

## Reference

- Score dictionary (formulas, healthy ranges, action triggers): `config/langfuse_scores.yaml` — single source of truth for what each `post_session` score means and when to act on it.
