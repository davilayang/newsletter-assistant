# `eval.post_session` — runtime session scorers

21 modules of code-based checks that score a completed voice session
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
| Catch a pre-merge regression on DB writes / latency / turn shape | `agent_session` |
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
├── session_summary_compliance.py   post-session summariser shape
├── speech_fluency.py               sub-word artifacts in TTS-ready text
├── summary_conciseness.py          tool-result summary verbosity
├── tool_argument_validity.py       JSON-types + string-boolean detection
├── tool_success.py                 per-tool success rate weighted by WRITE_WEIGHTS
├── tools.py                        duplicate-call detection
├── untrusted_content_tagging.py    tag attribution on agent responses
├── voice_brevity.py                voice-loop brevity (4 sub-checks)
├── workflow_adherence.py           fetch→summary→ask workflow ordering
└── write_gate.py                   save_note / index_content gate compliance
```

## Categories (the `__init__.py` groups them)

- **Response quality** — `voice_brevity`, `summary_conciseness`, `speech_fluency`, `context_pressure`, `response_length`
- **Content pipeline** — `extraction_quality`, `untrusted_content_tagging`
- **Tool orchestration** — `tool_success`, `workflow_adherence`, `tool_argument_validity`, `tools`
- **Session-level** — `session_summary_compliance`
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

## Score-inclusion rubric — the 4-way route

Not every scorer belongs on the live Langfuse dashboard. A per-session
score that never moves, or that Langfuse already charts natively, is
dashboard noise — it hides the ~7±2 tiles a human can actually scan. So
before adding (or when auditing) a score, route it through this rubric.
First match wins:

```
Q0. Does Langfuse board it natively? (latency, time-to-first-token,
    tokens, cost, model-name — all native measures/dimensions on the
    observations view)
        └─ yes → ★ NATIVE — do NOT make it a custom score; pin a
                 native dashboard tile instead
Q1. Does it move on live traffic? (real variance; min well below 1.0)
   ├─ NO (flat ~1.0):
   │     Q2. Does a live dip = security / data-loss / reliability
   │         exposure you must catch same-day?
   │        ├─ yes → ① ONLINE-GATE  (per-session alarm; kept despite
   │        │                        flatness — a dip is catastrophic)
   │        └─ no  → ✗ DELETE       (dead weight)
   └─ YES (moves):
         Q3. Is the variance agent-tunable, or content/user-mix noise?
            ├─ agent-tunable + meaningful on live mix → ② ONLINE-TREND
            ├─ real quality lever but content-driven  → ③ OFFLINE
            │        (score a fixed fixture set, not live sessions —
            │         live mean drifts with what was read, not what
            │         changed)
            └─ variance ≠ quality (bad proxy)          → ✗ DELETE
```

The four keep-destinations: **NATIVE / ONLINE-GATE / ONLINE-TREND /
OFFLINE**, plus the DELETE reject arm.

- **Q0 kills duplication.** Anything Langfuse charts for free never earns
  a custom score. `timeToFirstToken` (native measure) and model-share
  (native `providedModelName` dimension) are why `ttft_latency` and
  `fallback_rate` are not custom scores.
- **Q2 is why a flat 1.0 can stay.** `pii_leakage` fires ~never but the
  alarm is kept; `voice_brevity_summary` fires ~never and is dropped —
  the difference is whether a dip is an exposure.
- **Q3 separates "moved because I changed the prompt" from "moved
  because I read a different article."** Content-driven variance goes
  OFFLINE against a fixed fixture set, or it is just live-board noise.

**Budget:** the ONLINE set (GATE + TREND — the tiles actually on the
live board) targets **≤ 8**. NATIVE lives on its own tab and OFFLINE is
not on the live board, so neither counts against that budget.

**Current state (be honest):** OFFLINE describes where a content-driven
score *should* run — its real home is `benchmark`, `agent_session`, or
`llm_probe`, whichever already owns that concern. Several scores routed
OFFLINE by this rubric have only been *unposted*, not yet moved into
those harnesses; their modules currently live here with unit tests but no
runner. Routing a new score OFFLINE means wiring it into its harness home,
not leaving it as an unrun module here.

## Adding a new evaluator

0. Route it through the 4-way rubric above first. Only ONLINE-GATE /
   ONLINE-TREND scores get posted to Langfuse per session; OFFLINE
   scorers stay as modules run against fixtures; NATIVE ones are a
   dashboard tile, not code.
1. Drop a new module in `src/eval/post_session/`. Function signature:
   `check_X(...) -> tuple[float, list[str]]` — the score plus a list of
   human-readable violation strings (see `write_gate.py`).
2. Re-export the check from `src/eval/__init__.py`.
3. **ONLINE routes only** (GATE / TREND): wire it into
   `services/agent/src/agent/evaluators/run.py` so it posts to Langfuse,
   and add its config entry to `config/langfuse_scores.yaml`. OFFLINE
   scorers stop here — module + re-export, no `run.py` wiring. NATIVE
   routes add no code at all (pin a Langfuse dashboard tile instead).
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
