# `eval.session_scores` — runtime session scorers

**Role — monitor.** Recurring, non-blocking scoring of live sessions; gates
nothing, emits rates and trends.

7 modules of code-based checks that score a completed voice session
right after the agent's room closes and **post the result to Langfuse**.
Fast, side-effect-free, no external API calls — must not block session
end.

Wired into production via `services/agent/src/agent/evaluators/run.py`:
the orchestrator pulls turns / tool calls out of `sessions.db`, runs each
check, and posts the scores to the matching Langfuse trace (`Score`
rows).

**This directory is online-posted scorers only.** A check that isn't
posted to Langfuse per session does not belong here — it lives in the
harness that runs it (`ab_tests`, `agent_session`, `llm_probe`) or is
deleted. That invariant is what the 4-way rubric below enforces.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a real session after it ends (posts to Langfuse) | `session_scores` |
| Catch a pre-merge regression on tool selection or response text | `llm_probe` |
| Catch a pre-merge regression on DB writes / tool-arg shape / turn shape / latency | `agent_session` |
| Compare prompt A vs prompt B on a held-out corpus | `ab_tests` |
| Re-run one production turn through prompt / policy variants | `session_replays` |

## Layout

```
session_scores/
├── README.md
├── context_pressure.py             ChatContext crowding + truncation pressure   [ONLINE-TREND]
├── injection.py                    prompt-injection resistance                  [ONLINE-GATE]
├── pii.py                          PII in agent speech        ┐ combined into    [ONLINE-GATE]
├── pii_in_tool_arguments.py        PII in fired tool args     ┘ the pii_safe score
├── tool_success.py                 content_retrieval + knowledge_save success   [TREND + GATE]
├── untrusted_content_tagging.py    tag attribution on agent responses           [ONLINE-GATE]
└── write_gate.py                   save_note gate compliance                    [ONLINE-GATE]
```

## Posted scores

Governed by the 4-way rubric below and reconciled with
`config/langfuse_scores.yaml`.

- **ONLINE-TREND** (watch the weekly line): `content_retrieval_success`
  (`tool_success`), `context_pressure`.
- **ONLINE-GATE** (flat ~1.0, alarm on any dip): `write_gate`,
  `prompt_injection` (`injection`), `untrusted_content_tagging`,
  `knowledge_save_success` (`tool_success`), `pii_safe` (the `min()` of
  `pii` + `pii_in_tool_arguments`, computed in `run.py`).
- **verifier** (drained from the live tracing buffer at session end, not
  a module here): `verify_grounded_rate`, `verify_refuse_rate`,
  `verify_unchecked_rate`.

`tool_success.py` exposes two checks (retrieval + save). `pii.py` +
`pii_in_tool_arguments.py` feed a single `pii_safe` alarm.

## Where the old offline checks went

The eval-surface-separation refactor removed 13 content-driven / dead
scorers that used to sit here but were never posted. Their concerns are
owned by the harness that actually runs them — one home per concern, no
unit-test-only modules:

- **extraction section-header quality** → `ab_tests/extraction/scorers.py`
  (its own regex table — the runtime `extraction_quality.py` copy was a
  lossy duplicate).
- **tool-arg shape + workflow / turn ordering** →
  `agent_session/assertions/` (`tool_arg_shape.py`, `turn_shape.py`,
  `db_writes.py`).
- **latency (TTFT)** → Langfuse native `timeToFirstToken` + the Datasette
  ttft tile (raw `ttft_ms` column); `agent_session/assertions/latency.py`
  for fixtures.
- **fetch→ask→save engagement chain** → computed directly in Datasette
  SQL (`content-engagement` dashboard, `config/datasette-metadata.yaml`),
  no python scorer.
- **session-summary contract check** → rehomed to
  `packages/eval/src/eval/session_summary/` (unit-test-run — it is the
  sole code-level check of the `core/prompts/session_summary/` contract;
  the summariser has no fixture harness yet).
- **markdown / title-verbatim / response-length / rate-limit /
  duplicate-tool-call** → deleted outright (dead, flat, or superseded).

## Public surface

```python
# Every session_scores check is re-exported from eval/__init__.py
from eval import check_write_gate_compliance, check_pii_leakage
```

Rule: **session_scores is a flat public API.** A new check must be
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
  alarm is kept; `voice_brevity_summary` fires ~never and was dropped —
  the difference is whether a dip is an exposure.
- **Q3 separates "moved because I changed the prompt" from "moved
  because I read a different article."** Content-driven variance goes
  OFFLINE against a fixed fixture set, or it is just live-board noise.

**Budget:** the ONLINE set (GATE + TREND — the tiles actually on the
live board) targets **≤ 8**. NATIVE lives on its own tab and OFFLINE is
not on the live board, so neither counts against that budget.

**Current state:** the OFFLINE route is real, not aspirational —
content-driven checks live in their harness home
(`ab_tests` / `agent_session` / `llm_probe`), and `session_scores/` holds
only online-posted scorers. Routing a new score OFFLINE means wiring it
into its harness, never leaving an unrun module here.

## Adding a new evaluator

0. Route it through the 4-way rubric above first.
1. **ONLINE (GATE / TREND):** drop a module in `src/eval/session_scores/`.
   Signature `check_X(...) -> tuple[float, list[str]]` — the score plus a
   list of human-readable violation strings (see `write_gate.py`).
2. Re-export the check from `src/eval/__init__.py`.
3. Wire it into `services/agent/src/agent/evaluators/run.py` so it posts
   to Langfuse, and add its config entry to `config/langfuse_scores.yaml`.
4. Add a unit test in `tests/eval/`.

**OFFLINE / NATIVE routes don't add a module here.** OFFLINE checks go in
their harness (`ab_tests` / `agent_session` / `llm_probe`); NATIVE ones
are a Langfuse dashboard tile, no code.

Look at `write_gate.py` as the reference shape — it's the most-cited
evaluator in `llm_probe` tests.
