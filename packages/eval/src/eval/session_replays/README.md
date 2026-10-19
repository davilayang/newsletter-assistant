# `eval.session_replays` — session-replay substrate

**Role — forensics.** Re-runs recorded production sessions through prompt /
policy / tool-binding variants to diagnose a specific regression; not a
standing gate and not a candidate race.

Faithfully re-run recorded voice-agent sessions through arbitrary
prompt / policy / intent / tool-binding variants. Designed for
human-in-the-loop forensics on real production turns — not for CI
regression (use turn_decisions) or aggregate metrics (no category — the
workbench notebooks).

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a completed voice session after it ends | `session_scores` |
| Catch a pre-merge regression on tool selection or response text | `turn_decisions` |
| Catch a pre-merge regression on DB writes / latency / turn shape | `run_effects` |
| Compare prompt A vs prompt B on a held-out corpus | **No category** — offline A/B has no package in this repo; that work happens by hand in the workbench notebooks (`packages/eval/notebooks/ab_*.ipynb`), eyeball-pass only |
| **Re-run one production turn through prompt / policy / intent / tool-binding variants** | `session_replays` |

Reach for session_replays when:

- A production turn went wrong and you want to A/B candidate fixes
  against the exact context the live agent saw, in 10 seconds rather
  than 30 minutes of `datasette` spelunking.
- You're iterating on a prompt / policy / intent-classifier change
  and want eyeball signal on real sessions before shipping.
- You want to localise a bug to a layer (prompt vs policy vs
  classifier) without writing production code.

## Layout

```
session_replays/
├── __init__.py
├── session.py            SessionReplay + ReplayTurn (loaders, point-in-time cards)
├── runner.py             run_ab + build_messages (SDK-agnostic invoke); TurnResponse + ToolCall for tool-aware replays
├── overrides.py          reclassify_intent + rotate_anchor + drop_topic_card + TurnOverride type (+ card-ablation sibling recipe)
├── render.py             column_html + display_columns (side-by-side notebook renderer; tool-call aware)
├── tools.py              ToolStub + recorded_tool_result (canned-result lookup from sessions.db.core_llm_calls)
├── sub_agent_lookup.py   get_core_llm_call + CallSource (live vs backfilled) for sessions.db.core_llm_calls reads
└── README.md             this file
```

Composers (`compose_policy_message`, `compose_topic_card_message`,
`compose_profile_card_message`, `select_response_policy`) live in
`packages/core/src/core/prompts/composers.py` and are imported by
both the production agent and this substrate — that's how session_replays
stays faithful.

## Production-faithful replay (start here)

`SessionReplay.production_messages(prompt_body, before_seq=...)` returns what
production's main-agent context held just before the event at `before_seq`
was generated: the system prompt, the timestamp-only session prefix, then
every user and assistant message, tool call and tool result in recorded
order. Run it through production's own LLM and tools:

```python
from agent.agent import _ALL_TOOLS, _MAIN_AGENT_PROMPT_SOURCE
from agent.model_factory import build_llm_for
from eval._shared.prod_llm import register_llm_provider, run_turn

register_llm_provider(build_llm_for)
messages = replay.production_messages(_MAIN_AGENT_PROMPT_SOURCE, before_seq=answer_seq)
turn = await run_turn(messages, tools=_ALL_TOOLS)
```

Set `before_seq` to the recorded assistant event you want to regenerate. For
an answer given after a tool call, that cutoff includes the tool output the
answer was built from.

Checked against Langfuse on 2026-10-19: for 25 production generations across
3 sessions whose full input was logged, the rebuilt list matched item for item.
Longer contexts are logged only as their last 127 items, which matched the
rebuilt list's tail. Answers given after a tool output send only the new items
(the Responses API chains `previous_response_id`), so those inputs cannot be
compared directly.

What it does not reproduce:
- **Per-turn cards.** It raises when `INJECT_TOPIC_CARD` or `INJECT_PROFILE_CARD`
  is on, because it does not place them.
- **Coach turns.** Events tagged `agent='coach'` are skipped, since the coach
  task runs its own context. Whether that task's turns merge back into the main
  context has not been verified.
- **Parallel tool batches and tool errors.** These are covered by unit tests
  only; no production session since 2026-10-09 had either.

`run_ab` / `build_messages` below build the older shape, with no tool calls in
history and Topic Card, Profile Card and Response Policy injected on every
turn. Keep them for deliberate card or policy ablations only.

## API in 30 lines

```python
from pathlib import Path
from eval.session_replays import SessionReplay, reclassify_intent, rotate_anchor, run_ab

replay = SessionReplay(
    "newsletter-94b0b07bf9ec",
    sessions_db_path=Path("/path/to/sessions.db"),
    corpus_db_path=Path("/path/to/corpus.db"),
)

async def invoke(messages):
    """Adapt the OpenAI-shaped role/content dict list to your LLM SDK."""
    ...

# Prompt-level A/B
result = await run_ab(replay, {"v2": v2_body, "v3": v3_body}, invoke=invoke, limit=20)

# Policy-level A/B (same prompt, surgical override)
result = await run_ab(
    replay,
    {"v2": v2_body},
    invoke=invoke,
    overrides=(
        rotate_anchor(max_consecutive=2),
    ),
)

# Tool-aware A/B — surface tool selections + args per variant
from eval.session_replays import TurnResponse, recorded_tool_result

async def invoke_with_tools(messages):
    """Notebook adapts its SDK's tool_calls into TurnResponse."""
    completion = await client.chat.completions.create(
        model=..., messages=messages, tools=openai_tool_schemas
    )
    msg = completion.choices[0].message
    return TurnResponse(
        text=msg.content or "",
        tool_calls=[
            ToolCall(name=tc.function.name, arguments=json.loads(tc.function.arguments))
            for tc in (msg.tool_calls or [])
        ],
    )

result = await run_ab(
    replay,
    {"v4": v4_body, "v5": v5_body},
    invoke=invoke_with_tools,
    tools=[
        # Faithful canned result — what the live agent actually saw.
        ("ask_about_content", recorded_tool_result(replay, "ask_about_content")),
        # Hardcoded literal works too when faithfulness isn't critical.
        ("save_note", "Note saved."),
    ],
)
# Each result.responses[label] is a TurnResponse:
#   .text         -> generated prose
#   .tool_calls   -> list[ToolCall(name, arguments)] in fired order

# Each result.turns[i] carries (without tools):
#   .turn_id, .ordinal, .user_text, .intent
#   .responses[variant_label] -> generated text (str) | TurnResponse
#   .recorded_response        -> what production actually said
```

## Notebooks

Each notebook is a thin consumer of this substrate (one knob → one
notebook), ~15 lines of substrate calls plus a render cell. The full
inventory (per-notebook purpose + config) and the
`<mode>_<knob>__<scope>.ipynb` naming convention live in
[`packages/eval/notebooks/README.md`](../../../notebooks/README.md) — the
canonical list; not duplicated here to avoid drift.

Add a new notebook when you have a new knob.

## Faithfulness contract — what's reproduced, what's not

| Layer | Replay reproduces? |
|---|---|
| Turn ordering + cumulative `ChatContext` history | ✓ |
| Point-in-time Profile Card (SCD-2 from `profile_attrs`) | ✓ |
| Topic Card per content (current snapshot from `topic_attrs`) | ✓ — see caveat |
| Response Policy reconstructed from `policy_log` | ✓ for pre-0.31.0 sessions. Post-0.31.0 (CHANGELOG 2026-06-01: `policy_log` frozen — production stopped writing rows when the per-turn intent classifier was deleted) `turns()` falls back to a neutral default `ResponsePolicy(opening_angle="explain", hook_anchor="", next_move_type="paraphrase_check")` and derives `topic_content_id` from the most recent preceding `fetch_subscription_item` / `fetch_user_content` tool_call's args (mirrors production's `set_active_content_id` write path in `services/agent/src/agent/tools/_common.py`). Faithful to current production behaviour — production no longer composes a policy message per turn either. |
| Composer outputs (system-message text) | ✓ (shared with prod via `core.prompts.composers`) |
| Session-rejoin memory context | Diverged (intentional). Production `build_chat_context` now injects timestamp-only (Phase 0 — prior-session summary injection removed). `SessionReplay.session_context()` deliberately retains the former summaries+timestamp shape so replays can A/B summaries-on vs -off against historic sessions. An on-summaries replay reconstructs the *former* production prefix, not today's. Timestamp pinned at recorded `started_at`, not `datetime.now`. |
| Same OpenAI / LiveKit LLM model snapshot | ✗ — model may have moved since the recorded session |
| `temperature` stochasticity | ✗ — `temp>0` makes lexical reproduction non-deterministic |
| Tool calls (`role='tool_call'` rows) | ✓ — when `run_ab(..., tools=[...])` is passed; `invoke` returns `TurnResponse(text, tool_calls)` and the runner threads fired-tool selections + args into `TurnResult.responses` for downstream rendering / assertion. The substrate itself doesn't execute tools — the notebook adapter wires its SDK's tool-call surface into the `TurnResponse` shape and resolves each fire to the matching `(name, canned_result)` stub from `tools=`. `recorded_tool_result(replay, caller_name)` reads the production session's actual tool output from `sessions.db.core_llm_calls` so the canned result on a fire matches what the live agent saw. Stubs are simple `(name, str)` only — callable-shape stubs (`(name, lambda args: ...)`) remain in the deferred list. |
| STT artifacts (Whisper transcription noise) | n/a — user_text is read after STT |

**Topic Card caveat:** the loader fetches the *current* `topic_attrs`
snapshot, not the snapshot as it existed at session time. In practice
Topic Cards rarely move; if you need historic snapshots, snapshot the
DB before re-running the extraction pipeline.

**core.llm call fidelity (post-v0.32.0):** `sessions.db.core_llm_calls`
captures the full input + output payload per `core.llm.call` /
`call_structured` invocation (`extract_content`, `ask_about_content`,
`profile_processor`, `summarize`). Replay can now reconstruct the exact
production call without wrapper-regex on legacy tool-result rows or
cross-DB joins with `corpus.contents`. Notebooks currently still use
the wrapper-regex path — the migration is forward-only (only sessions
recorded post-v0.32.0 have rows), so the natural shape is a shared
helper that prefers `core_llm_calls` and falls back to the existing
reconstruction for older sessions. The replay-side `CallSource` (live
vs backfilled) is derived at read time from a `timestamp >=
V032_DEPLOY_TS` check, not from a row column.

## Interpreting metric deltas

Lexical / lock-rate metrics have a noise floor (`temperature>0`, stale
topic_attrs, no tool replay, model snapshot drift). On a typical
20-turn session that floor is roughly ±5–10 points; treat smaller
deltas as inconclusive, not as evidence. Lock-rate parity with
production is sufficient to claim "substrate reproduces the symptom";
it is **not** sufficient to claim "this fix works." For the latter,
run an LLM-judge over `(recorded, candidate_A, candidate_B)` triples
on top of the replay outputs.

## Diagnostic patterns

### Lock-in symptom — same anchor / concept repeated turn after turn

1. Query `policy_log` for top-anchor recurrence — if production already
   shows >50% on one anchor, the lock is upstream of the LLM:

   ```sql
   SELECT hook_anchor, COUNT(*) FROM policy_log
   WHERE session_id = ? GROUP BY hook_anchor ORDER BY 2 DESC;
   ```

2. Run `ab_policy__session.ipynb` to test:
   - `baseline` (no override) — confirms replay reproduces the symptom
   - `anchor_rotation` — does forcing rotation break the lock?
   - `explore_intent` — does re-classifying "tell me something else"
     turns break it?

3. The branch that drops lock-rate names the fix layer:
   - rotation works → fix in `select_response_policy` (composer)
   - explore works → fix in intent classifier
   - neither → fix in prompt body (use `ab_prompt__session.ipynb`)

### Cross-session sweep (future)

Currently per-session forensics. To sweep N sessions through one
candidate fix, build a small loop on top of `run_ab` and aggregate
the per-session metrics. If sweeps become a primary use case,
promote the loop into the substrate.

## Pulling prod data into a local replay DB

Local `data/sessions.db` only contains local-dev sessions. Production
sessions live on the Hetzner VM. Two ways to load one:

1. **`scp` the DB files down** (full snapshot):
   ```bash
   scp hcloud:~/newsletter-assistant/data/sessions.db /tmp/prod_sessions.db
   scp hcloud:~/newsletter-assistant/data/corpus.db /tmp/prod_corpus.db
   ```
   Then point `SESSIONS_DB` + `CORPUS_DB` in the notebook config at
   `/tmp/prod_*.db`.

2. **Datasette JSON API** (single-session, no full file copy):
   Tunnel via `uv run poe tunnel` (or hit `https://<vm-tailnet-host>/databases/`
   directly on Tailscale), then `urllib`-fetch the rows for that
   session into a synthetic local DB matching the SessionReplay schema.
   Pattern is shown end-to-end in this repo's commit history (search
   for `ds_query` in the notebooks).

## Adding a new variant or override

Most replay work is done from a notebook — the substrate is small on
purpose. Two extension shapes worth knowing:

1. **New A/B knob (prompt / policy / intent / shape variant).** Add a
   notebook under `packages/eval/notebooks/` named
   `<mode>_<knob>__<scope>.ipynb` (see `packages/eval/notebooks/README.md`).
   It should be ~15 lines of substrate calls — load `SessionReplay`,
   pass variant labels into `run_ab`, render via `eval.session_replays.render`.
   Don't fork the substrate.

2. **New override predicate** (e.g. you want to rotate a *third* anchor
   slot, or reclassify under a new rule). Add a function in
   `overrides.py` that returns a `TurnOverride`; export it from
   `__init__.py`; notebooks import it from `eval.session_replays`. The two
   reference shapes are `reclassify_intent` and `rotate_anchor`.

When the same logic appears in 2+ notebooks, **promote it into the
substrate** — that's the rule that brought `render.py` (2026-06-01) and
`tools.py` + `tools=[...]` (2026-06-15) over from "deferred" to
shipped. The "Scope deliberately kept narrow" section below is the
inverse rule: don't ship substrate for a single notebook's convenience.

## Scope deliberately kept narrow

Per advisor review during PR #320:

- **In:** loader, composer sharing, cumulative-history runner,
  predicate-style overrides for intent + anchor rotation.
- **Out (defer until a real consumer needs it):** `persist.py` (JSON
  result snapshots), built-in drift-CI job, dict-keyed override
  variants, callable-shape tool stubs (`(name, lambda args: ...)`).
- **Shipped once a second consumer crossed the "twice in a row" bar:**
  `render.py` (`column_html` / `columns_row_html` / `display_columns` —
  shared flex-column HTML across ≥3 notebooks) and `tools.py` +
  `tools=[...]` on `run_ab` (`(name, canned_result_str)` stubs for
  tool-selection signal). Per-move rationale + dates are in the CHANGELOG.

If you find yourself reaching for one of the deferred pieces twice in
a row, that's the signal to build it.
