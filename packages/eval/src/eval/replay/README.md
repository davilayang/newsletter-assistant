# `eval.replay` — session-replay substrate

Faithfully re-run recorded voice-agent sessions through arbitrary
prompt / policy / intent / tool-binding variants. Designed for
human-in-the-loop forensics on real production turns — not for CI
regression (use llm_probe) or aggregate metrics (use benchmark).

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a completed voice session after it ends | `session_scores` |
| Catch a pre-merge regression on tool selection or response text | `llm_probe` |
| Catch a pre-merge regression on DB writes / latency / turn shape | `agent_session` |
| Compare prompt A vs prompt B on a held-out corpus | `benchmark` |
| **Re-run one production turn through prompt / policy / intent / tool-binding variants** | `replay` |

Reach for replay when:

- A production turn went wrong and you want to A/B candidate fixes
  against the exact context the live agent saw, in 10 seconds rather
  than 30 minutes of `datasette` spelunking.
- You're iterating on a prompt / policy / intent-classifier change
  and want eyeball signal on real sessions before shipping.
- You want to localise a bug to a layer (prompt vs policy vs
  classifier) without writing production code.

## Layout

```
replay/
├── __init__.py
├── session.py            SessionReplay + ReplayTurn (loaders, point-in-time cards)
├── runner.py             run_ab + build_messages (SDK-agnostic invoke); TurnResponse + ToolCall for tool-aware replays
├── overrides.py          reclassify_intent + rotate_anchor + drop_topic_card + TurnOverride type (+ card-ablation sibling recipe)
├── render.py             column_html + display_columns (side-by-side notebook renderer; tool-call aware)
├── tools.py              ToolStub + recorded_tool_result (canned-result lookup from sessions.db.core_llm_calls)
├── sub_agent_lookup.py   get_core_llm_call + CallSource (live vs backfilled) for sessions.db.core_llm_calls reads
├── card_ablation_probe.py  reusable single-turn card-ON vs card-OFF probe on real prod turns (escalation + judge-ready source); swap ARMS/FRAME for a new card ablation (e.g. Profile Card). Manual dev harness — needs OPENAI_API_KEY + prod-snapshot DBs
└── README.md             this file
```

Composers (`compose_policy_message`, `compose_topic_card_message`,
`compose_profile_card_message`, `select_response_policy`) live in
`packages/core/src/core/prompts/composers.py` and are imported by
both the production agent and this substrate — that's how replay
stays faithful.

## API in 30 lines

```python
from pathlib import Path
from eval.replay import SessionReplay, reclassify_intent, rotate_anchor, run_ab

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
from eval.replay import TurnResponse, recorded_tool_result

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

## Card-ablation probe

`card_ablation_probe.py` is a reusable single-turn card-ON vs card-OFF
probe over recorded production sessions. It replays each real turn
twice — once with a per-turn injected card (e.g. the Topic Card), once
with the card ablated via an `overrides.py` `TurnOverride` — on the
exact recorded history (teacher-forced via `build_messages`), invokes
the production LLM (`gpt-4.1-mini`) with the real tool schema bound,
and records per-arm whether verified retrieval fired plus the answer
text and a judge-ready source excerpt to a JSON file.

It is a **manual dev harness, not CI** — needs `OPENAI_API_KEY` and a
local prod snapshot of `data/sessions.db` + `data/corpus.db` (see
"Pulling prod data into a local replay DB" above). Run:
`set -a; source .env; set +a; PROBE_K=3 uv run python -m eval.replay.card_ablation_probe`.

**The faithfulness judge is not in the script.** The script only emits
`results/card_ablation_probe.json` (escalation booleans + answer text +
source per arm). Judging whether an answer is grounded, hedged, or
ungrounded is a main-thread handoff: dispatch an Opus subagent
(cross-family vs the gpt-4.1-mini arms) over that JSON with a rubric —
a script cannot dispatch a harness subagent itself.

**To reuse it for a new card ablation** (e.g. Profile Card instead of
Topic Card), the module docstring documents three swap points marked
`# SWAP`:

1. **`ARMS`** — the override tuples per arm (card-on = no override,
   card-off = the ablation override). For a Profile Card ablation,
   write a `drop_profile_card` sibling in `overrides.py` (its docstring
   sketches the recipe: `replace(t, profile_card={})` for every turn,
   no policy re-selection needed — the Profile Card doesn't drive the
   response-policy `hook_anchor`, so blanking it can't leak back
   through the policy line).
2. **`FRAME`** — the `(session_id, needle, ask_type, card_state)` rows
   mined from production: sessions where the relevant card was present
   and the user asked a question the ablation should separate on.
   `needle` is a case-insensitive substring that locates the target
   user turn; `card_state` is a free label for slicing.
3. **The judge rubric** — swap per ablation when dispatching the
   main-thread Opus subagent step above.

## Notebooks

Each notebook is a thin consumer (one knob → one notebook):

| Notebook | Knob | When |
|---|---|---|
| `packages/eval/notebooks/ab_prompt__session.ipynb` | prompt body | testing a `main_agent/<label>.md` change |
| `packages/eval/notebooks/ab_policy__session.ipynb` | policy + intent | diagnosing lock-in / anchor symptoms |
| `packages/eval/notebooks/ab_anchor__session.ipynb` | anchor mechanism (4 legs: current, anchor-on, no-policy, no-policy+v4 prompt) | measuring whether anchor injection earns its keep; per-leg prompt-label support |
| `packages/eval/notebooks/dump__turn.ipynb` | none (faithfulness) | single-turn ground-truth inspection + substrate-drift check |

Naming follows `<mode>_<knob>__<scope>.ipynb` — see `packages/eval/notebooks/README.md`.

Add a new notebook when you have a new knob — they're ~15 lines of
substrate calls plus a render cell.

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
   pass variant labels into `run_ab`, render via `eval.replay.render`.
   Don't fork the substrate.

2. **New override predicate** (e.g. you want to rotate a *third* anchor
   slot, or reclassify under a new rule). Add a function in
   `overrides.py` that returns a `TurnOverride`; export it from
   `__init__.py`; notebooks import it from `eval.replay`. The two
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
  variants, callable-shape tool stubs.
- **Promoted from deferred (2026-06-01):** `render.py` — was originally
  deferred under the "keep render inline" guidance. Four notebooks
  (`dump__turn`, `dump_exact__turn`, `ab_prompt__session`,
  `ab_tieback__turn`) had inline copies of the same flex-column HTML
  helper. Past the "twice in a row" threshold, extracted under
  `eval.replay.render` with `column_html` / `columns_row_html` /
  `display_columns` (`ab_subagent__turn` uses a different grid layout
  and stays inline by design).
- **Promoted from deferred (2026-06-15):** `tools.py` + `tools=[...]`
  kwarg on `run_ab` — was originally deferred ("tool-binding runner
  (`tools=[...]` stubs)") because no consumer needed tool-selection
  signal. Consumer that crossed the bar: Notion bug
  `380d130d-6131-81d0-…f98` (Summary Exhaustivity Bias). Both failure
  modes A (confabulated denial — "did v5 fire `ask_about_content`?")
  and B (save_note insertion under source attribution — "did the
  body derive from the Topic Card or from the user's earlier prompt?")
  need tool-call args in the result. Stub-shape kept simple per the
  original spec: `(name, canned_result_str)` only. `TurnResponse(text,
  tool_calls)` is the structured return; `render.column_html` handles
  it alongside the legacy `str` return without breaking notebook
  back-compat. `sub_agent_lookup` already-existed module documented
  on this pass (was missing from the module surface).

If you find yourself reaching for one of the deferred pieces twice in
a row, that's the signal to build it.
