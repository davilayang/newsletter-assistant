# newsletter-eval

Evaluation harness for the voice-AI knowledge assistant. Two categories live here, distinguished by **when** they run:

| Category | When | What | Wired into |
|---|---|---|---|
| `eval.post_session` | After every voice session | Deterministic, code-based scorers over the transcript + tool-call timeline | `services/agent/evaluators/run.py` → Langfuse traces + `sessions.db` |
| `eval.benchmark`    | Offline, on demand        | A/B prompt comparisons with LLM-as-judge for prompt iteration | `scripts/run_extraction_eval.py` |

The split is structural, not just organisational: `post_session` is **fast, side-effect-free, no external API calls** (must not block session end); `benchmark` **calls real LLMs** and is run by hand or in CI when iterating on a prompt.

For run-time scenario tests (DeepEval YAML scenarios driving the live agent), see [`EVALS.md`](../../EVALS.md) at the repo root — they live under `tests/agent/scenarios/` and use the post-session evaluators as success criteria.

## Import paths

The public surface is `from eval import ...` — every post_session check is re-exported at the package root. Submodule paths (`eval.post_session.X`) are also valid and used by tests, but consumers should prefer the root import.

```python
# Post-session evaluators — public surface
from eval import check_write_gate_compliance, check_pii_leakage

# Benchmark internals — import directly, no root re-export
from eval.benchmark.extraction.scorers import adaptive_shape_score
from eval.benchmark.extraction.runner import run_ab_for_item
from eval.benchmark.extraction.schema import GoldenItem, ABVerdict
```

Rule of thumb: **post_session is a flat public API; benchmark is a structured library.** A new post_session check must be re-exported from `eval/__init__.py`; a new benchmark suite stays under its own subpackage and consumers import what they need.

## Folder layout

```
packages/eval/
├── README.md                          ← this file
├── src/eval/
│   ├── __init__.py                    ← re-exports the post_session checks
│   ├── post_session/                  ← runtime scorers
│   │   ├── write_gate.py
│   │   ├── markdown.py
│   │   ├── pii.py
│   │   ├── injection.py
│   │   ├── voice_brevity.py
│   │   └── ... (23 modules total)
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

Look at `write_gate.py` as the reference shape — it's the most-cited evaluator in scenario tests.

## benchmark — offline prompt iteration

Currently one suite: `extraction/` — A/B harness for the sub-agent extraction prompt that condenses fetched articles before they enter the voice agent's ChatContext.

**The pipeline** (see [`ai-plannings/2026-05-10_subagent-extraction-redesign.md`](../../ai-plannings/2026-05-10_subagent-extraction-redesign.md) for the design spec):

1. **Fixture** — `tests/eval/fixtures/extraction_golden.yaml` lists `GoldenItem`s with `content_id`, `source_key`, `split` (dev/held_out/adversarial), and `expected_shape_tags` (categorical descriptors of what the source supports).
2. **Extract** — for each item, run both prompt variants A and B against the same source content via `gpt-4.1-mini` at T=0.3 (mirrors production).
3. **Score** — `adaptive_shape_score` checks that each variant produces sections matching the source's shape tags (e.g. `has_mechanism` → "Mechanism, method, or approach:" with non-empty content).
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

# A/B with a different judge rubric (default v1 = engine-v2-era proxy rubric; v2 = F15 user-value)
uv run python -m scripts.run_extraction_eval \
    --a candidate_v2 --b candidate_v3 --judge-prompt v2
```

Output: pretty-printed per-item verdicts to stdout, plus two files in `results/extraction_eval/<timestamp>_<a>_vs_<b>_judge-<v>.{json,md}`:
- `.json` — machine-readable full results for diffing across runs
- `.md` — human-readable per-item review log (extractions + each judge's reasoning); skim this when validating a re-run

Add `--verbose` to print judge reasoning fields live to stdout as well.

### Where prompts live

Extraction prompts and judge system prompts are stored as **markdown files**, so iteration is a prompt diff rather than a code diff and the file renders cleanly in any markdown viewer.

| Prompt | File |
|---|---|
| Extraction prompts (`v0_legacy`, `v1`, `v2`, `v3`, ...) | `packages/core/src/core/extraction_prompts/<label>.md` — single source of truth, shared with the agent runtime |
| Production selection | `Settings.extraction_prompt_label` (env: `EXTRACTION_PROMPT_LABEL`, default `v3`) — agent loads this label at startup |
| `current` meta-label | Resolves at call time to whatever `extraction_prompt_label` is set to — useful for the eval CLI so an A/B against "the current production prompt" doesn't need to track version bumps |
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

1. Drop a new file at `packages/core/src/core/extraction_prompts/<label>.md`. Include a design-notes header so future maintainers know why this version exists.
2. `PROMPT_LABELS` and `get_prompt()` discover it automatically — no registry edit needed.
3. Run `--a current --b <label>` to A/B against the live production prompt.
4. To make it production, set `EXTRACTION_PROMPT_LABEL=<label>` (or change the default in `core/config.py`).

### Adding a new judge rubric

1. Drop a new file at `packages/eval/src/eval/benchmark/extraction/judges/system_prompts/judge_vN.md`. Include a design-notes header explaining what changed vs the previous version.
2. The output schema (`reasoning`, `winner`, `confidence`, ...) must match `JudgeVerdict` in `schema.py` — Pydantic validation rejects anything else.
3. Run with `--judge-prompt vN`.

### Adding a new benchmark suite

The `extraction/` pattern transfers: create a sibling package (e.g. `summary/`, `routing/`) with the same shape — `schema.py`, `prompts.py`, `extract.py` (or your variant runner), `scorers.py`, `judges/`, `runner.py`. The fixture lives under `tests/eval/fixtures/`. The CLI lives under `scripts/`.

## Future categories

When the next eval need arises and doesn't fit `post_session/` or `benchmark/`, add a sibling category — don't shoehorn it. Candidates we've already named:
- **`scenario/`** (TODO — bring the existing `tests/agent/scenarios/` DeepEval YAML scenarios into this package). They're evals masquerading as unit tests: they drive a live agent with mocked tools, use DeepEval as a library, and use post_session evaluators as success criteria. Belongs alongside the other eval categories. Migration shape: harness code lives in `packages/eval/src/eval/scenario/`; the pytest entry point stays in `tests/` and imports from it (so pytest auto-discovery keeps working); the YAML fixtures move to `packages/eval/scenarios/` (or similar). Same flavour of refactor as the `post_session/` migration in PR #254.
- **`calibration/`** — multi-source eval for prompts that have to behave correctly across many input shapes (e.g. system-prompt redesigns where post_session checks are too narrow)
- **`prod_ab/`** — live A/B over real sessions (when we can afford the risk surface)

## Reference

- Spec for the current extraction A/B: [`ai-plannings/2026-05-10_subagent-extraction-redesign.md`](../../ai-plannings/2026-05-10_subagent-extraction-redesign.md)
- Empirical findings from prompt iteration: [`ai-findings/2026-05-10_extraction-prompt-tests.md`](../../ai-findings/2026-05-10_extraction-prompt-tests.md)
- Run-time scenario tests: [`EVALS.md`](../../EVALS.md)
