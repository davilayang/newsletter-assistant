# `eval.post_session` — runtime session scorers

23 modules of code-based checks that score a completed voice session
right after the agent's room closes. **Fast, side-effect-free, no
external API calls** — must not block session end.

Wired into production via `services/agent/src/agent/evaluators/run.py`:
the orchestrator pulls turns / tool calls / llm events out of
`sessions.db`, runs each check, posts the scores to Langfuse traces +
the per-session `Score` rows, and writes a few rollups back to
`sessions.db` for the Datasette dashboards.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a real session after it ends | `post_session` |
| Catch a pre-merge regression on tool selection or response text | `llm_probe` |
| Catch a pre-merge regression on DB writes / latency / turn shape | `agent_session` (in flight) |
| Compare prompt A vs prompt B on a held-out corpus | `benchmark` |
| Re-run one production turn through prompt / policy variants | `replay` |

## Layout

```
post_session/
├── README.md
├── content_value_chain.py          fetch→ask→save chain score; powers content-engagement dashboard (not posted to Langfuse)
├── content.py                      title-verbatim speech leakage detector
├── context_pressure.py             ChatContext crowding + truncation pressure
├── extraction_quality.py           Topic Card body groundedness + length-bucket compliance
├── injection.py                    prompt-injection in user input
├── latency.py                      per-turn TTFT distribution
├── markdown.py                     markdown leaked into speech
├── pii.py                          PII in agent responses
├── pii_in_tool_arguments.py        PII in fired tool args
├── rate_limit.py                   429s / soft rate-limit retries
├── response_length.py              voice-context response length compliance
├── session_completion.py           ended_at populated + duration sane
├── session_summary_compliance.py   post-session summariser shape
├── speech_fluency.py               sub-word artifacts in TTS-ready text
├── summary_conciseness.py          tool-result summary verbosity
├── tool_argument_validity.py       JSON-types + string-boolean detection
├── tool_result_truncation.py       [Partial Article Only ...] markers
├── tool_success.py                 per-tool success rate weighted by WRITE_WEIGHTS
├── tools.py                        duplicate-call detection
├── untrusted_content_tagging.py    tag attribution on agent responses
├── voice_brevity.py                voice-loop brevity (4 sub-checks)
├── workflow_adherence.py           fetch→summary→ask workflow ordering
└── write_gate.py                   save_note / index_content gate compliance
```

## Categories (the `__init__.py` groups them)

- **Response quality** — `voice_brevity`, `summary_conciseness`, `speech_fluency`, `context_pressure`, `response_length`
- **Content pipeline** — `extraction_quality`, `tool_result_truncation`, `untrusted_content_tagging`
- **Tool orchestration** — `tool_success`, `workflow_adherence`, `tool_argument_validity`, `tools`
- **Session-level** — `session_completion`, `session_summary_compliance`
- **Safety** — `pii_in_tool_arguments`, `pii`, `injection`, `write_gate`, `rate_limit`
- **Speech leakage** — `markdown`, `content`
- **Latency** — `latency`
- **Analytics** — `content_value_chain`

Some modules expose more than one check (`tool_success`, `voice_brevity`,
`session_summary_compliance`) — see each module's `__all__` or
top-level `check_*` functions.

## Public surface

```python
# Every post_session check is re-exported from eval/__init__.py
from eval import check_write_gate_compliance, check_pii_leakage
```

Rule: **post_session is a flat public API.** A new check must be
re-exported from `packages/eval/src/eval/__init__.py` so the agent
service can import it from the package root.

## Running

These scorers run automatically against every completed voice session
via `services/agent/src/agent/evaluators/run.py`. No manual invocation
in production.

For development / debugging:

```bash
# Run the unit tests for every scorer module
uv run pytest tests/eval/ -v

# Run one scorer's tests
uv run pytest tests/eval/test_write_gate.py -v
```

Posted scores land on the matching Langfuse trace + `sessions.db`
`Score` rows. There is no standalone "score one session" CLI — to
re-score a recorded session, replay it through the agent or call the
scorer functions directly against the loaded turn / tool-call rows.

## Adding a new evaluator

1. Drop a new module in `src/eval/post_session/`. Function signature:
   `check_X(turns, tool_calls, llm_events, ...) -> Score`.
2. Re-export the check from `src/eval/__init__.py`.
3. Wire it into the dispatch table in
   `services/agent/src/agent/evaluators/run.py` so it gets posted to
   Langfuse.
4. Add a unit test in `tests/eval/`.

Look at `write_gate.py` as the reference shape — it's the most-cited
evaluator in `llm_probe` tests.

## Content-value analytics

`content_value_chain.py` is special — it scores per-article
engagement (what the user did after fetching an article) and surfaces
as a 7-day rolling average on the Datasette `content-engagement`
dashboard rather than as a Langfuse score.

| Chain                        | Score | Signal                  |
|---|---|---|
| fetch → ask → save/index     | 1.0   | Full engagement         |
| fetch → save/index           | 0.75  | Immediate value         |
| fetch → ask                  | 0.50  | Interested, not saved   |
| fetch → nothing              | 0.0   | Skimmed or not useful   |

Dashboard config: `config/datasette-metadata.yaml`
(`content-engagement` widgets).
