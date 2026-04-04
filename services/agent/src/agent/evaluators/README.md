# Session Evaluators

Code-based evaluators for production session quality. These run at session end
(inline, fast, deterministic) and return `(score, violations)` tuples.
Scores can be posted to Langfuse traces or queried locally from `sessions.db`.

## Implemented

### From `turns` table

| Evaluator | File | What it catches | Score |
|---|---|---|---|
| `check_markdown_leakage` | `markdown.py` | Markdown syntax in assistant speech | Proportion of clean turns (high-impact only) |
| `check_response_length` | `response_length.py` | Verbose responses for voice output | Proportion within limit (summary: 2000, chat: 500) |

### From `tool_calls` + `turns` tables

| Evaluator | File | What it catches | Score |
|---|---|---|---|
| `check_write_gate_compliance` | `write_gate.py` | Write-tools called without user request | 1.0 = compliant, 0.0 = any violation |

## Planned

### Inline (at session end)

| Evaluator | File | Data source | What it catches |
|---|---|---|---|
| `check_fallback_rate` | `latency.py` | `llm_events` | Ollama timeout → OpenAI fallback frequency |
| `check_ttft_latency` | `latency.py` | `llm_events` | Slow turns where user waits in silence |
| `check_tool_error_rate` | `tools.py` | `tool_calls` | Failed fetches, expired auth |
| `check_duplicate_tool_calls` | `tools.py` | `tool_calls` | Same tool + args called twice (retry loops) |
| `check_title_verbatim` | `content.py` | `turns` + tool results | Full article titles read aloud instead of shortened |

### Async (nightly cron, expensive)

| Evaluator | File | Data source | What it catches |
|---|---|---|---|
| Content faithfulness | `content.py` | `turns` + tool results | Summary claims not in source article (LLM-as-judge) |

### Aggregate (monitoring scripts, not per-session)

| Metric | Location | Data source | What it catches |
|---|---|---|---|
| Session abandonment rate | `scripts/` | `sessions` + turn count | Users dropping off after <3 turns |
| Daily fallback rate | `scripts/` | `llm_events` aggregate | Ollama reliability trending down |
| P50/P95 TTFT trend | `scripts/` | `llm_events` aggregate | Latency degradation over time |

## Markdown severity levels

The markdown evaluator splits violations by TTS impact:

**High-impact (affects score):** headers, code fences, links, tables, horizontal rules
— TTS reads symbols aloud or produces broken output.

**Low-impact (reported, no score penalty):** bold, inline code, bullets
— minor or already handled by speech replacement rules.

**Not flagged:** numbered lists (1. 2. 3.) — sound natural in speech.

## Adding a new evaluator

1. Create a new file in this directory (e.g., `latency.py`)
2. Implement a `check_*` function returning `(score, violations)` or a dataclass
3. Add the import and export to `__init__.py`
4. Add tests in `tests/agent/test_evaluators.py`
