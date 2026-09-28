# Tracing reference

How Langfuse tracing works in the voice agent — read this before editing `services/agent/src/agent/tracing.py` or adding a new LLM-call / tool / per-turn observation.

Companion code: [`tracing.py`](../src/agent/tracing.py), [`core/llm/`](../../../packages/core/src/core/llm/), and the event handlers near the bottom of [`agent.py`](../src/agent/agent.py).

## Two entry points, one shared setup

`_configure_otel(...)` builds the TracerProvider + Langfuse exporter and is the only place that does — both entry points call it, so they cannot drift on provider construction, export filtering, release, or environment.

- **`init()`** — production. Reads `LANGFUSE_*` from the environment, groups spans under the live `_session_id`, stamps every span `"voice_session"`, exports only `_EXPORT_SPAN_NAMES` (`_should_export_span`), and additionally wires the `core.llm` injection points (observation sink, session id provider, event/call sinks) and the `profile_processor` trace-id provider — none of which an eval run has a real session or DB to write to.
- **`init_for_eval(run_id, environment, *, trace_name_provider)`** — the merge gates (`packages/eval/src/eval/_shared/run_context.py`). Provider + exporter only, no `core.llm`/`profile_processor` wiring. Groups spans under `run_id` (one Langfuse session per `poe`-task invocation), names each span for the probe in flight via `trace_name_provider`, and exports every span (`_export_every_span`) rather than the production allow-list, since a merge-gate run emits none of the TTS/VAD/fallback-adapter plumbing that allow-list exists to drop.

Both are best-effort: a missing Langfuse key or a broken exporter degrades to "tracing disabled" and never raises into the caller — for `init_for_eval` that means it must never be able to fail a gate.

---

## The two parallel destinations

Both write to the same Langfuse session (grouped by `session.id` = LiveKit room name), but they create **independent traces**.

| System | What it covers | Code | Path to Langfuse |
|---|---|---|---|
| **OpenTelemetry** | LiveKit-auto-instrumented spans: `agent_session`, `agent_turn`, `user_turn`, `llm_node`, `llm_request` (GENERATION), `function_tool`, `tts_node` | LiveKit Agents framework + `_SessionIdSpanProcessor` injects `session.id` / `user.id`. `on_start` skips SDK-created spans (`is_langfuse_span`) — stamping them would rename their traces to the caller's trace name. It stamps that name (a `session_id_provider` / `trace_name_provider` pair the caller supplies — production defaults to `_session_id` / `"voice_session"`; `init_for_eval` passes the run id and the in-flight probe's name) on every LiveKit span, since the true root is dropped by the export filter, and captures `_trace_id` off the next LiveKit span at any depth (scope prefix `"livekit"`) — the root is gone by the time `set_session_id` clears it. `on_end` lifts the prompt-cache hit count out of `llm_request`'s `lk.llm_metrics` blob into `gen_ai.usage.input_cached_tokens`, the attribute Langfuse's OTel route prices from | Langfuse SDK v4 registers as an OTel span exporter; the export filter is also caller-supplied — production's `_should_export_span` allow-lists `_EXPORT_SPAN_NAMES`, `init_for_eval` passes `_export_every_span` (admit everything, since a gate run emits none of the plumbing spans that allow-list exists to drop) |
| **Langfuse SDK (custom)** | Per-turn traces (`session_turn_NNN`) and observations nested under them: `tool:<name>` (SPAN), `llm:<caller>` (GENERATION) | Hand-rolled in `tracing.py` — `emit_turn_trace`, `_turn_root`, `_emit_turn`, `_add_observation_to_last_turn`, `add_llm_call_observation` | The turn's ROOT is opened once via `start_observation(trace_context={"trace_id": …})`, enqueued on the same OTel batch processor as the row above. Children are minted off that root via `root.start_observation(...)`, never their own `trace_context` — the SDK flags anything carrying a trace_id as a trace root, and a turn may have only one. `propagate_attributes` carries only `session_id`, `user_id`, `version`: `trace_name`/`tags` would leak through the OTel context to a LiveKit span opened inside the block and rename `voice_session`. `release` is set on the client. Children find their root by `trace_id` in `_turn_roots` rather than ambient context, since regens attach from a daemon thread after the root has ended. `add_llm_call_observation` passes `model=` (the bare name Langfuse matches prices on) and `usage_details=`, which is what types a child as a GENERATION; tool children omit both and stay unpriced SPANs |

The reason for two systems: the OTel side gives us LiveKit's pipeline view essentially for free, but it groups everything under ONE parent trace per voice session — not friendly for per-turn analysis. The custom side emits one trace per user-assistant pair, which is what the Langfuse UI's session view organises around.

Both now leave the process over OTLP (`POST /api/public/otel/v1/traces`). They previously differed here: the custom side posted to the legacy batch-ingestion endpoint, which Langfuse Cloud removes on 2026-11-16. One consequence of the shared transport is that `_should_export_span` — the quota allow-list — also sees the SDK-created per-turn observations, and drops anything it does not recognise **silently**. It admits them via `is_langfuse_span(span)`; removing that clause makes every per-turn trace disappear with no error anywhere.

---

## What you see in Langfuse for one session

```
session = pr-review-XXXXXXXX  (or newsletter-<short-id> for the frontend)
│
├─ "voice_session" trace (OTel side, ONE per voice session)
│  │
│  ├─ agent_session                       ← top-level wrapper
│  │  ├─ user_turn                        ← per user utterance; carries the
│  │  │                                     STT model/provider, spans
│  │  │                                     speech-start → turn-committed
│  │  ├─ llm_node                         ← per LLM call wrapper
│  │  │  └─ llm_request (GENERATION)      ← THE model call.
│  │  │                                     `.input` = full chronological message stack.
│  │  │                                     This is where you see exactly what the LLM was asked,
│  │  │                                     including every injected Topic Card / Profile Card
│  │  │                                     system message.
│  │  ├─ function_tool                    ← LiveKit-internal, around each tool dispatch
│  │  └─ tts_node                         ← per TTS synthesis
│  │
│  └─ (also surfaces a "" empty-name trace — same OTel root span, named "voice_session"
│      via _SessionIdSpanProcessor.on_start but list views can show the bare span)
│
├─ session_turn_001 trace (Langfuse SDK side)
│  │  ONE per (user, assistant) pair, or per pending user input flushed by a tool_call
│  │  input/output/metadata fields hold the user text, assistant reply, per-turn fields
│  │  Atomic: emitted once and not updated
│  │
│  ├─ tool:<name>                         ← from emit_turn_trace(role="tool_call")
│  └─ llm:<caller> (GENERATION, priced)   ← from add_llm_call_observation
│
├─ session_turn_002 trace
└─ session_turn_NNN trace
```

The OTel `llm_request` is the source of truth for "what did the model see?". The Langfuse SDK `session_turn_NNN` is the source of truth for "what happened on this turn, with what intent, against what topic/profile?". Both are needed.

---

## Module-level state in `tracing.py`

The Langfuse SDK side keeps buffers because `session_turn_*` traces are atomic — we gather everything for a turn, then emit at the moment that closes it.

```
Buffer state (cleared on emit + on set_session_id)
├─ _session_id                      — room name; tags every OTel span + every emitted trace
├─ _trace_id                        — OTel trace_id of the parent voice_session trace (captured at first span)
├─ _turn_counter                    — monotonic, drives session_turn_NNN naming
├─ _pending_user_message            — user text waiting for assistant or tool emit to flush
├─ _pending_transcript_confidence   — STT confidence; attaches to the next assistant turn
├─ _pending_llm_metrics             — from metrics_collected event (model, tokens, ttft, is_fallback)
├─ _pending_topic_meta              — topic_content_id, topic_attrs_count
├─ _pending_topic_card_message      — composed "Topic card:\n- attribute: value" block
├─ _pending_profile_meta            — profile_attrs_count, profile_source ("card"|"none")
├─ _pending_profile_card_message    — composed "User profile:\n- attribute: value" block
├─ _pending_turn_trace_id           — UUID pre-allocated at turn entry; reused by _emit_turn
├─ _pending_answer_stats            — list of answer_stats dicts from every ask_about_content call (observe-only — the tool never refuses); NOT cleared on turn emit — accumulates across the whole session, drained ONCE at session end into answer_* Langfuse scores
├─ _last_turn_trace_id              — trace_id of the most recently emitted session_turn_*
├─ _turn_roots                      — trace_id -> the turn's root observation, opened by `_turn_root()` when the trace_id is allocated (inject-phase sub-agent calls need something to nest under before emit). Kept past the turn so late children still attach; capped at `_MAX_RETAINED_TURN_ROOTS` (64) because each holds a whole OTel span
├─ _turn_root_span_ids              — trace_id -> that root's id. Never pruned, so present here but absent from `_turn_roots` means evicted; a child arriving then is dropped rather than given a second competing root
├─ _turn_roots_lock                 — guards the check-then-create in `_turn_root()`, which the regen thread and the voice loop can enter at once
└─ _turn_trace_names                — trace_id -> the turn's name (`session_turn_NNN`)

The two `_pending_*_message` buffers carry the literal text that was appended to the LLM's `chat_ctx`. At assistant emit, they're concatenated into the `session_turn_NNN.input` chat array (Topic Card → Profile Card → user). Empty buffers are skipped. The two `_pending_*_meta` dicts carry the FIELDS that become filterable metadata on the same trace. Pair them: every new injection layer adds one meta dict + one composed-message string.
```

`_pending_turn_trace_id` is the trickiest. It exists because **`conversation_item_added` for the user message fires LATER than the inject phase** — see "Event-ordering gotchas" below. `begin_user_turn()` pre-allocates the id at turn entry so any sub-agent fired during the inject phase pins to the correct upcoming turn.

---

## Lifecycle of one user turn

```
T0  User speaks (voice) or types (text)
    └─ STT processes → OTel: user_turn span on voice_session trace
                       (auto, LiveKit-managed). One span for the whole
                       user turn — endpointing wait plus recognition, not
                       one span per recognition request.

T1  on_user_turn_completed(turn_ctx, new_message)         ← voice path
    OR _safe_text_input_cb(sess, ev)                      ← text path
    │
    ├─ /help bypass check (short-circuit, no LLM)
    │
    ├─ tracing.begin_user_turn()
    │  └─ pre-allocates _pending_turn_trace_id (UUID)
    │     Required: conversation_item_added for the user message fires
    │     AFTER this callback returns, so without pre-allocation any
    │     sub-agent fired during the inject phase would pin to the
    │     previous turn's id.
    │
    └─ inject_context_for_turn:
         inject_per_turn → injects Topic Card only when `content_id` is set
         AND settings.inject_topic_card is on, and Profile Card only when
         settings.inject_profile_card is on (both default off — flag gated
         after a card-ablation eval found the system-role Topic Card
         suppressed `ask_about_content`'s retrieval via authority inversion;
         the eval ran while `ask_about_content` still had an in-tool
         verify/hedge/refuse gate, since removed for the always-on
         observe-only shape, but the authority-inversion finding is about
         message-role ranking and still holds, so the Profile Card was
         gated on the same finding). With a flag off, inject_per_turn
         returns the corresponding count fields at 0 and the composed
         message as "" — buffer_topic_card / buffer_profile_card still run
         but with an empty message, so no "Topic card:" / "User profile:"
         block appears in the turn trace.
         → tracing.buffer_topic_card / buffer_profile_card

T2  generate_reply / framework continues
    │
    └─ OTel: llm_node + llm_request GENERATION on voice_session trace
       llm_request.input = full chronological message stack
       (THIS is where injected cards + directives become visible to the LLM)

T3  conversation_item_added for the user message arrives LATE
    └─ emit_turn_trace(role="user", content=text)
       sets _pending_user_message; _pending_turn_trace_id stays
       (idempotent re-allocation check: never overwrites)

T4  IF the LLM emitted a function_call:
    │
    ├─ Tool body runs inside the asyncio loop
    │  May call core.llm.call (e.g. extract_content):
    │  - if no filler assistant message preceded the tool, falls back
    │    to _pending_turn_trace_id (the in-flight id)
    │  - if a filler message preceded it, _last_turn_trace_id has already
    │    advanced via _emit_turn → falls back correctly there
    │
    │  For profile_processor (daemon-thread regen, fires from
    │  user_store.add_fact via _schedule_profile_regen):
    │  schedule_regeneration snapshots _pending_turn_trace_id at
    │  SCHEDULE time and forwards it as the trace_id param to
    │  core.llm.call.
    │
    ├─ OTel: function_tool span on voice_session trace
    │
    └─ function_tools_executed event → emit_turn_trace(role="tool_call")
       │
       ├─ flushes _pending_user_message into a NEW session_turn_NNN
       │  via _build_turn_payload() + _emit_turn (attaches buffered
       │  Topic/Profile meta + transcript_confidence + LLM metrics;
       │  reuses _pending_turn_trace_id, then clears it,
       │  sets _last_turn_trace_id)
       │  Topic/Profile buffers intentionally kept alive for the
       │  subsequent assistant emit (operator's primary diagnostic view)
       │
       └─ adds tool:<name> SPAN nested under the new turn

T5  LiveKit metrics_collected event
    └─ buffer_llm_metrics(model, tokens, ttft, is_fallback)
       → _pending_llm_metrics (attaches at the next assistant emit)

T6  conversation_item_added for the assistant reply
    └─ emit_turn_trace(role="assistant", content=text, metrics=..., agent=...)
       │
       └─ _emit_turn creates a session_turn trace (or reuses the one
          a tool_call emit already made), merging metadata from:
            - LiveKit metrics (_format_metrics)
            - _pending_llm_metrics
            - _pending_topic_meta
            - _pending_profile_meta
            - interrupted, transcript_confidence (if any)
            - agent (direct kwarg, not buffered — "coach" when the
              apply-coaching AgentTask produced the turn, else omitted;
              merged straight into the metadata dict, no chat_ctx message)
          
          Both the assistant emit and the earlier tool_call user-flush
          build their (input_val, metadata) via the private helper
          `_build_turn_payload()`. The helper assembles:
            - metadata: LLM metrics + Topic/Profile meta +
              transcript_confidence + interrupted flag
            - input_val: chat-message array when any system message was
              buffered (Topic Card → Profile Card → user text), or a
              bare user-text string when nothing was injected.
              Slots are skipped when empty (arxiv content with no Topic
              Card → entry omitted, not present-but-blank).
          
          GOAL: session_turn_NNN.input is a faithful summary of what
          shaped THIS turn's response, so the operator can read the
          per-turn trace without drilling into the parent voice_session
          > llm_node > llm_request to see the system-message stack.
          
          All buffers cleared. _last_turn_trace_id set.

T7  TTS speaks the reply
    └─ OTel: tts_node span on voice_session trace

End-of-session (on idle timeout or shutdown):
└─ end_session_and_summarize(session_id)
   ├─ tracing.force_flush()        ← flushes batched OTel spans
   ├─ evaluate_session             ← runs session_scores evaluators
   ├─ post_scores_to_langfuse      ← attaches scores to the voice_session trace
   └─ spawn detached subprocess to write sessions.db.sessions.summary
```

---

## Event-ordering gotchas

These are the surprises that cost us a live-review cycle to find. Read before changing how observations get attributed to turns.

### `conversation_item_added` fires LATE for the user message

The LiveKit framework adds the user message to the session's chat history at the end of the turn-entry callback or during `sess.generate_reply(user_input=…)`. The `conversation_item_added` event handler in `agent.py` (which calls `emit_turn_trace(role="user")`) therefore fires AFTER the inject phase — too late to pre-allocate the trace_id for a sub-agent that runs during inject.

**Implication:** any per-turn sub-agent fired during the inject phase needs `_pending_turn_trace_id` pre-allocated by `begin_user_turn()` before inject runs. Both `on_user_turn_completed` and `_safe_text_input_cb` already call this after the `/help` bypass.

### `function_tools_executed` fires AFTER the tool body

LiveKit's `function_tools_executed` event fires once tool bodies have returned. Any sub-agent invoked from inside a tool (`fetch_user_content → extract_content`, `update_profile → profile_processor` regen) runs BEFORE `emit_turn_trace(role="tool_call")` advances `_last_turn_trace_id` to the in-flight turn.

**Implication:** in-loop sub-agents called from within a tool that emits NO filler assistant message before the tool would pin to the previous turn. The fallback in `_add_observation_to_last_turn` prefers `_pending_turn_trace_id` over `_last_turn_trace_id`, which handles this. For daemon-thread regens, the explicit snapshot via `schedule_regeneration → triggering_trace_id` propagation handles it.

### Daemon threads don't inherit OTel context

Python's contextvars are per-thread. When `schedule_regeneration` spawns a daemon thread that calls `asyncio.run(_run())`, the fresh event loop has no inherited OTel context.

**Implication:** sub-agent calls from daemon threads cannot rely on OTel context propagation. The Langfuse-SDK side works because it reads module-level state (GIL-safe), but the trace_id must be passed in explicitly via the `trace_id` kwarg on `core.llm.call`. The OTel side was dropped entirely (#292) — kept too little signal to be worth the complexity.

### `_pending_turn_trace_id` overwrite hazard

`emit_turn_trace(role="user")` is ALSO a pre-allocation site (for code paths that don't go through `begin_user_turn`, e.g. test fixtures). Its allocation is gated by `if _pending_turn_trace_id is None:` so it never overwrites a value `begin_user_turn` already set. Don't drop the guard.

---

## How to add a new sub-agent observation

Three flavours, pick by the call's invocation pattern.

### A. In-loop, fired during a turn-entry callback

E.g. an intent classifier or any pre-LLM analysis.

```python
# Caller (inside on_user_turn_completed or _safe_text_input_cb):
#   tracing.begin_user_turn() has already been called.
#   Just call core.llm.call with trace_id=None.
result = await core.llm.call(
    content=user_text,
    instruction=YOUR_INSTRUCTION,
    caller_name="your_caller",
    # trace_id omitted — falls back to _pending_turn_trace_id
)
```

If you need extra fields on the SPAN (e.g. to distinguish multiple callers with the same `caller_name`), use `add_llm_call_observation`'s `metadata` kwarg directly. `call_structured` already does this — it merges `{"schema": ModelName}` into the SPAN metadata automatically so different structured-output callers are distinguishable in the Langfuse UI. Plain `call()` does not forward extra metadata; if you need custom fields on a plain-`call()` observation, call `tracing.add_llm_call_observation(..., metadata={...})` at the observation site instead of going through `core.llm.call`.

Verify in Langfuse: the `llm:your_caller` SPAN should land on `session_turn_NNN` matching the user's input.

### B. In-loop, fired from inside a function_tool body

E.g. extraction during a fetch.

```python
# Caller: inside the tool function (no special prep needed).
# If your tool emits a filler assistant message before doing work,
# _last_turn_trace_id is already correct. If not, the fallback to
# _pending_turn_trace_id handles it.
result = await core.llm.call(
    content=article_md,
    instruction=YOUR_INSTRUCTION,
    caller_name="your_caller",
)
```

### C. Daemon-thread / detached-task, fired AFTER the triggering turn closes

E.g. background regen triggered by a data-layer hook (the profile_processor pattern).

```python
# In your background-trigger scheduler (the equivalent of
# schedule_regeneration in profile_processor.py):
from knowledge import profile_processor  # uses the same registry pattern

# At schedule time (still in the triggering call stack):
triggering_trace_id = profile_processor._trace_id_provider() if profile_processor._trace_id_provider else None

# Pass it through to the async coroutine:
async def _run():
    await your_async_work(triggering_trace_id=triggering_trace_id)

# ...spawn / schedule...
```

```python
# In your async work, pass it through:
result = await core.llm.call(
    content=...,
    instruction=...,
    caller_name="your_caller",
    trace_id=triggering_trace_id,  # explicit pin
)
```

Or, if you're adding a new background regen entirely, mimic
`profile_processor.register_trace_id_provider` — the agent layer registers
the provider in `tracing.init()` so `knowledge/` keeps zero dependency on
`agent/`.

---

## How to add a new per-turn metadata field

E.g. a new "what generated this turn?" classification that should be filterable in the Langfuse UI. If the new layer ALSO injects a system message into the LLM's chat_ctx (e.g. an additional card), do both halves — the metadata fields AND the composed message — in one pass so they stay in lockstep.

1. **Add a buffer pair** in `tracing.py`, mirroring `buffer_topic_card`:
   ```python
   _pending_yourthing_meta: dict | None = None
   _pending_yourthing_message: str | None = None

   def buffer_yourthing(
       *,
       field_a: str,
       field_b: int,
       composed_message: str | None = None,
   ) -> None:
       global _pending_yourthing_meta, _pending_yourthing_message
       _pending_yourthing_meta = {
           "yourthing_field_a": field_a,
           "yourthing_field_b": field_b,
       }
       _pending_yourthing_message = composed_message or None
   ```

   Skip the `_message` buffer if your layer doesn't inject anything into chat_ctx (i.e. it's pure metadata for filtering, with no LLM-visible side effect).

2. **Merge meta in `emit_turn_trace`'s assistant branch** alongside the existing meta buffers:
   ```python
   if _pending_yourthing_meta:
       metadata.update(_pending_yourthing_meta)
   ```

3. **Add the composed message to the chat-array assembly in `_build_turn_payload`** — slot it in the priority order that matches what the LLM saw on the LiveKit side. `_build_turn_payload` builds the `injected_system_messages` list consumed by ALL emit sites (assistant, tool_call user-flush, flush_pending):
   ```python
   injected_system_messages: list[str] = [
       msg for msg in (
           _pending_topic_card_message,
           _pending_profile_card_message,
           _pending_yourthing_message,  # ← position matters: where did your layer
                                          #    append to chat_ctx relative to the others?
       ) if msg
   ]
   ```

4. **Clear BOTH buffers after emit + in `set_session_id`** — both sites already clear the existing buffers, just add the two new globals to those lists. Forgetting either side is the most common bug in this dance.

5. **Call `buffer_yourthing(..., composed_message=msg)` at the point your data is ready.** The natural place is inside the inject methods in `agent.py` (or `inject_per_turn` in `memory/context.py`) right next to where the message gets appended to chat_ctx. Pass the EXACT SAME string to both — never re-compose or paraphrase. Note that `_build_turn_payload` is called by both the tool_call user-flush AND the assistant emit, so the composed message will appear in whichever trace is emitted first. Topic/Profile buffers are intentionally preserved across the tool_call flush so they land on the assistant emit too — keep the same pattern for any new injection layer.

6. **Add tests** in `tests/agent/test_tracing.py`:
   - meta-attached-to-assistant-turn (mirrors `TestTopicCardBuffer`)
   - cleared-after-use
   - session-reset-clears-it
   - composed message appears in trace.input chat array in the right position (mirrors `test_all_injected_system_messages_appear_in_chat_array`)

Field naming convention: prefix with your subsystem name (e.g. `policy_*`, `topic_*`, `profile_*`) so Langfuse UI filters group cleanly.

---

## How to add a new OTel span to the export allow-list

`_EXPORT_SPAN_NAMES` controls which LiveKit-auto-instrumented (or any OTel) spans actually reach Langfuse, via production's `_should_export_span`. The default is restrictive on purpose — TTS / VAD / fallback adapters generate lots of plumbing spans that burn quota. This allow-list is production-only: `init_for_eval` installs `_export_every_span` instead, so a new span name never needs adding here to show up in a merge-gate trace.

To export a new name:

```python
# tracing.py
_EXPORT_SPAN_NAMES = frozenset({
    ...
    "your_new_span_name",
})
```

Or use a name-prefix match by adding it to the special-case in `_should_export_span` (currently `"gen_ai" in name` catches Anthropic / OpenAI auto-traces).

**This allow-list fails closed and silently when upstream renames a span.** It matches literal names from someone else's instrumentation, so a livekit-agents upgrade that renames a span drops that signal with no error and no log line. This has already happened once: the list carried `stt_node` / `stt_request`, correct in livekit-agents 1.4.3; a later version consolidated STT tracing onto a `user_turn` span, and STT tracing sat at zero spans for an extended period while LLM / TTS / turn spans kept reporting normally. After a livekit-agents bump, verify the names still exist rather than assuming a quiet board means a quiet system — grep the installed package for `start_span(` and compare, or log-and-drop unknown names for one session and diff against this list.

Then in your code, wrap the work in the span:

```python
with _tracer.start_as_current_span("your_new_span_name") as span:
    span.set_attribute("langfuse.observation.type", "span")  # or "generation"
    span.set_attribute("your.attr", value)
    ...
```

Caveat: OTel-side spans land on the `voice_session` parent trace. They do NOT land on per-turn `session_turn_NNN` traces — for that, use `add_llm_call_observation` or `_add_observation_to_last_turn` directly.

---

## Where things live

| File | Role |
|---|---|
| `services/agent/src/agent/tracing.py` | All Langfuse SDK custom code: buffers, `emit_turn_trace` (takes a direct `agent` kwarg — "coach" tags apply-coaching turns, merged into trace metadata, no buffering), `_turn_root`, `_emit_turn`, `_add_observation_to_last_turn`, `add_llm_call_observation`, OTel setup, span allow-list, and `get_environment()` — the scores API below does not inherit the environment from the client, so callers pass it |
| `services/agent/src/agent/evaluators/run.py` | `post_scores_to_langfuse` writes via `langfuse.api.scores.create(...)` (`POST /api/public/scores`), not the SDK's `create_score` — that queues onto the legacy `/api/public/ingestion`, removed 2026-11-16. Passes `environment` explicitly and an idempotent `id=f"{trace_id}-{name}"` so reruns overwrite |
| `services/agent/src/agent/agent.py` (turn-entry hooks) | `on_user_turn_completed` (voice) and `_safe_text_input_cb` (text) — both call `begin_user_turn` then the inject methods |
| `services/agent/src/agent/agent.py` (event handlers) | `conversation_item_added`, `function_tools_executed`, `metrics_collected` → drive `emit_turn_trace` and `buffer_llm_metrics` |
| `packages/core/src/core/llm/` | `call()` and `call_structured()` — post `add_llm_call_observation` after every single-turn LLM call. Both accept a `trace_id` kwarg for explicit pinning to a specific turn trace. `call_structured` also passes `extra_observation_metadata={"schema": ModelName}` so the structured-output schema is visible as a `schema` field on the Langfuse SPAN. `agent.tracing.init()` registers four injection points on this module at boot (`observation_sink`, `session_id_provider`, `llm_event_sink`, `core_llm_call_sink` — the last persists the full input/output payload to `sessions.db.core_llm_calls` so replay reads single-table); the chain factory now reads `config/models.yaml` directly and no longer needs a `chain_builder` registration. The message array sent to the model is built by the private `_build_messages(content, instruction)` helper and has a **three-message shape**: `[SystemMessage(_SUB_AGENT_ROLE_PREAMBLE), HumanMessage(content), HumanMessage(_INSTRUCTION_REFERENCE_PREFIX + instruction)]`. The stable preamble is the OpenAI auto-cache prefix that fires across repeated calls on the same article (e.g. `extract_content` → `ask_about_content` within a session). Editing `_SUB_AGENT_ROLE_PREAMBLE` or `_INSTRUCTION_REFERENCE_PREFIX` busts every in-flight prompt-cache entry for sub-agent calls. |
| `packages/knowledge/src/knowledge/profile_processor.py` | Provider-registration pattern for daemon-thread regens (`register_trace_id_provider`) — the agent layer wires it in `tracing.init()`. Reusable for other background regens that need turn-attribution. |

---

## Verifying tracing changes

After any non-trivial change to `tracing.py` or any new sub-agent call:

1. Run `uv run pytest tests/agent/test_tracing.py tests/knowledge/test_profile_processor.py -v` — covers the buffer machinery + trace_id propagation.
2. Drive a live session via `/review-with-livekit-session` (skill at `.claude/skills/review-with-livekit-session/`). Pick probe turns that exercise each new path.
3. Cross-check the run in Langfuse:
   - Per-turn `session_turn_NNN` metadata has the fields you expect.
   - Sub-agent SPANs land on the correct turn (filter by `session.id`).
   - `llm_request.input` contains the injected system messages.
4. If a sub-agent's SPAN is missing despite SQLite ground-truth saying it ran, the most likely cause is daemon-thread context loss — pass an explicit `trace_id`.

See [`.claude/skills/review-with-livekit-session/playbook.md`](../../../.claude/skills/review-with-livekit-session/playbook.md) "Langfuse signals" section for per-component span names to look for.
