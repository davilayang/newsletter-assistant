# Tracing reference

How Langfuse tracing works in the voice agent — read this before editing `services/agent/src/agent/tracing.py` or adding a new LLM-call / tool / per-turn observation.

Companion code: [`tracing.py`](../src/agent/tracing.py), [`core/llm.py`](../../../packages/core/src/core/llm.py), and the event handlers near the bottom of [`agent.py`](../src/agent/agent.py).

---

## The two parallel destinations

Both write to the same Langfuse session (grouped by `session.id` = LiveKit room name), but they create **independent traces**.

| System | What it covers | Code | Path to Langfuse |
|---|---|---|---|
| **OpenTelemetry** | LiveKit-auto-instrumented spans: `agent_session`, `stt_node`, `llm_node`, `llm_request` (GENERATION), `function_tool`, `tts_node` | LiveKit Agents framework + `_SessionIdSpanProcessor` injects `session.id` / `user.id` | Langfuse SDK v4 registers as an OTel span exporter; `_should_export_span` allow-lists the names worth keeping (`_EXPORT_SPAN_NAMES`) |
| **Langfuse SDK (custom)** | Per-turn traces (`session_turn_NNN`) and observations nested under them: `tool:<name>`, `llm:<caller>` | Hand-rolled in `tracing.py` — `emit_turn_trace`, `_emit_turn`, `_add_observation_to_last_turn`, `add_llm_call_observation` | Direct `_langfuse_client.api.ingestion.batch(...)` via `_run_ingestion` (off-thread to avoid blocking the asyncio loop) |

The reason for two systems: the OTel side gives us LiveKit's pipeline view essentially for free, but it groups everything under ONE parent trace per voice session — not friendly for per-turn analysis. The custom side emits one trace per user-assistant pair, which is what the Langfuse UI's session view organises around.

---

## What you see in Langfuse for one session

```
session = pr-review-XXXXXXXX  (or newsletter-<short-id> for the frontend)
│
├─ "voice_session" trace (OTel side, ONE per voice session)
│  │
│  ├─ agent_session                       ← top-level wrapper
│  │  ├─ stt_node / stt_request           ← per user utterance
│  │  ├─ llm_node                         ← per LLM call wrapper
│  │  │  └─ llm_request (GENERATION)      ← THE model call.
│  │  │                                     `.input` = full chronological message stack.
│  │  │                                     This is where you see exactly what the LLM was asked,
│  │  │                                     including every injected Topic Card / Profile Card /
│  │  │                                     lens / Response Policy system message.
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
│  └─ llm:<caller>                  ← from add_llm_call_observation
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
├─ _pending_lens_meta               — lens, lens_chosen_by, lens_facts_count
├─ _pending_lens_message            — composed lens text; becomes trace.input chat array entry
├─ _pending_policy_meta             — policy_intent, opening_angle, hook_anchor, next_move_type, content_id
├─ _pending_policy_message          — composed policy directive ("Shape this turn as: X. Anchor on: Y…")
├─ _pending_topic_meta              — topic_content_id, topic_attrs_count
├─ _pending_topic_card_message      — composed "Topic card:\n- attribute: value" block
├─ _pending_profile_meta            — profile_attrs_count, profile_source ("card"|"raw_facts"|"none")
├─ _pending_profile_card_message    — composed "User profile:\n- attribute: value" block
├─ _pending_turn_trace_id           — UUID pre-allocated at turn entry; reused by _emit_turn
└─ _last_turn_trace_id              — trace_id of the most recently emitted session_turn_*

The four `_pending_*_message` buffers carry the literal text that was appended to the LLM's `chat_ctx`. At assistant emit, they're concatenated into the `session_turn_NNN.input` chat array (Topic Card → Profile Card → Lens → Policy → user). Empty buffers are skipped. The four `_pending_*_meta` dicts carry the FIELDS that become filterable metadata on the same trace. Pair them: every new injection layer adds one meta dict + one composed-message string.
```

`_pending_turn_trace_id` is the trickiest. It exists because **`conversation_item_added` for the user message fires LATER than the inject phase** — see "Event-ordering gotchas" below. `begin_user_turn()` pre-allocates the id at turn entry so any sub-agent fired during the inject phase pins to the correct upcoming turn.

---

## Lifecycle of one user turn

```
T0  User speaks (voice) or types (text)
    └─ STT processes → OTel: stt_node span on voice_session trace
                       (auto, LiveKit-managed)

T1  on_user_turn_completed(turn_ctx, new_message)         ← voice path
    OR _safe_text_input_cb(sess, ev)                      ← text path
    │
    ├─ /help bypass check (short-circuit, no LLM)
    │
    ├─ tracing.begin_user_turn()
    │  └─ pre-allocates _pending_turn_trace_id (UUID)
    │     Required: conversation_item_added for the user message fires
    │     AFTER this callback returns, so without pre-allocation any
    │     sub-agent fired in T2 would pin to the previous turn's id.
    │
    └─ asyncio.gather(
         inject_lens_for_turn:
           inject_per_turn → picks lens, composes lens message,
           injects Topic Card + Profile Card + lens system msgs,
           writes sessions.db.lens_log
           → tracing.buffer_lens / buffer_topic_card / buffer_profile_card

         inject_response_policy_for_turn:
           classify_turn_intent → core.llm.call(intent_classifier)
             └─ add_llm_call_observation (trace_id=None)
                falls back to _pending_turn_trace_id
                → llm:intent_classifier SPAN nested under the in-flight turn
           select_response_policy → compose_policy_message →
             inject system msg into chat_ctx,
             write sessions.db.policy_log
           → tracing.buffer_policy
       )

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
       │  via _emit_turn (reuses _pending_turn_trace_id, then clears it,
       │  sets _last_turn_trace_id)
       │
       └─ adds tool:<name> SPAN nested under the new turn

T5  LiveKit metrics_collected event
    └─ buffer_llm_metrics(model, tokens, ttft, is_fallback)
       → _pending_llm_metrics (attaches at the next assistant emit)

T6  conversation_item_added for the assistant reply
    └─ emit_turn_trace(role="assistant", content=text, metrics=...)
       │
       └─ _emit_turn creates a session_turn trace (or reuses the one
          a tool_call emit already made), merging metadata from:
            - LiveKit metrics (_format_metrics)
            - _pending_llm_metrics
            - _pending_lens_meta
            - _pending_topic_meta
            - _pending_profile_meta
            - _pending_policy_meta
            - interrupted, transcript_confidence (if any)
          
          If any per-turn system message was buffered (Topic Card,
          Profile Card, lens, or Policy directive) AND no tool emitted
          first, trace.input is a chat-message array in the order the
          LLM saw them:
            [{role: system, content: Topic Card},
             {role: system, content: Profile Card},
             {role: system, content: Lens instruction},
             {role: system, content: Policy directive},
             {role: user,   content: user text}]
          Slots are skipped when empty (arxiv content with no Topic Card
          → entry omitted, not present-but-blank). When NOTHING was
          injected → input falls back to a bare user-text string.
          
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
   ├─ evaluate_session             ← runs post_session evaluators
   ├─ post_scores_to_langfuse      ← attaches scores to the voice_session trace
   └─ spawn detached subprocess to write sessions.db.sessions.summary
```

---

## Event-ordering gotchas

These are the surprises that cost us a live-review cycle to find. Read before changing how observations get attributed to turns.

### `conversation_item_added` fires LATE for the user message

The LiveKit framework adds the user message to the session's chat history at the end of the turn-entry callback or during `sess.generate_reply(user_input=…)`. The `conversation_item_added` event handler in `agent.py` (which calls `emit_turn_trace(role="user")`) therefore fires AFTER the inject phase — too late to pre-allocate the trace_id for a sub-agent that runs during inject.

**Implication:** any per-turn sub-agent (currently `intent_classifier`, future ones) needs `_pending_turn_trace_id` pre-allocated by `begin_user_turn()` before the inject phase runs. Both `on_user_turn_completed` and `_safe_text_input_cb` already call this after the `/help` bypass.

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

1. **Add a buffer pair** in `tracing.py`, mirroring `buffer_policy` / `buffer_topic_card`:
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

3. **Add the composed message to the chat-array assembly** in the same branch — slot it in the priority order that matches what the LLM saw on the LiveKit side:
   ```python
   injected_system_messages: list[str] = [
       msg for msg in (
           _pending_topic_card_message,
           _pending_profile_card_message,
           _pending_lens_message,
           _pending_policy_message,
           _pending_yourthing_message,  # ← position matters: where did your layer
                                          #    append to chat_ctx relative to the others?
       ) if msg
   ]
   ```

4. **Clear BOTH buffers after emit + in `set_session_id`** — both sites already clear the existing buffers, just add the two new globals to those lists. Forgetting either side is the most common bug in this dance.

5. **Call `buffer_yourthing(..., composed_message=msg)` at the point your data is ready**, BEFORE the assistant emit. The natural place is inside the inject methods in `agent.py` (or `inject_per_turn` in `memory/context.py`) right next to where the message gets appended to chat_ctx. Pass the EXACT SAME string to both — never re-compose or paraphrase.

6. **Add tests** in `tests/agent/test_tracing.py`:
   - meta-attached-to-assistant-turn (mirrors `TestPolicyBuffer`)
   - cleared-after-use
   - session-reset-clears-it
   - composed message appears in trace.input chat array in the right position (mirrors `test_all_injected_system_messages_appear_in_chat_array`)

Field naming convention: prefix with your subsystem name (e.g. `policy_*`, `topic_*`, `profile_*`) so Langfuse UI filters group cleanly.

---

## How to add a new OTel span to the export allow-list

`_EXPORT_SPAN_NAMES` controls which LiveKit-auto-instrumented (or any OTel) spans actually reach Langfuse. The default is restrictive on purpose — TTS / VAD / fallback adapters generate lots of plumbing spans that burn quota.

To export a new name:

```python
# tracing.py
_EXPORT_SPAN_NAMES = frozenset({
    ...
    "your_new_span_name",
})
```

Or use a name-prefix match by adding it to the special-case in `_should_export_span` (currently `"gen_ai" in name` catches Anthropic / OpenAI auto-traces).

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
| `services/agent/src/agent/tracing.py` | All Langfuse SDK custom code: buffers, `emit_turn_trace`, `_emit_turn`, `_add_observation_to_last_turn`, `add_llm_call_observation`, OTel setup, span allow-list, score posting |
| `services/agent/src/agent/agent.py` (turn-entry hooks) | `on_user_turn_completed` (voice) and `_safe_text_input_cb` (text) — both call `begin_user_turn` then the inject methods |
| `services/agent/src/agent/agent.py` (event handlers) | `conversation_item_added`, `function_tools_executed`, `metrics_collected` → drive `emit_turn_trace` and `buffer_llm_metrics` |
| `packages/core/src/core/llm/` | `call()` and `call_structured()` — post `add_llm_call_observation` after every single-turn LLM call. Both accept a `trace_id` kwarg for explicit pinning to a specific turn trace. `call_structured` also passes `extra_observation_metadata={"schema": ModelName}` so the structured-output schema is visible as a `schema` field on the Langfuse SPAN. `agent.tracing.init()` registers three injection points on this module at boot (`observation_sink`, `session_id_provider`, `llm_event_sink`); the chain factory now reads `config/models.yaml` directly and no longer needs a `chain_builder` registration. The message array sent to the model is built by the private `_build_messages(content, instruction)` helper and has a **three-message shape**: `[SystemMessage(_SUB_AGENT_ROLE_PREAMBLE), HumanMessage(content), HumanMessage(_INSTRUCTION_REFERENCE_PREFIX + instruction)]`. The stable preamble is the OpenAI auto-cache prefix that fires across repeated calls on the same article (e.g. `extract_content` → `ask_about_content` within a session). Editing `_SUB_AGENT_ROLE_PREAMBLE` or `_INSTRUCTION_REFERENCE_PREFIX` busts every in-flight prompt-cache entry for sub-agent calls. |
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
