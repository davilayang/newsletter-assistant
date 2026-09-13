# Prompt families

Versioned markdown prompts shared across the OS. Five families today:

- **`main_agent/`** — the LiveKit voice agent's system prompt. Consumed by
  `services/agent/src/agent/agent.py` at import time. A `main_agent` slot
  under `packages/eval/src/eval/ab_tests/` is queued as a future A/B suite
  — when it lands, it loads from here too. Labels: `v1`–`v4`,
  `v4-no-policy` (ablation); `v5` — forks `v4`, adds the
  save_note/save_brief Save-rubric section; `v6` — v5 plus the one-line
  `**Apply-asks:**` routing pointer to `start_apply_coaching` (load-bearing at
  the time: docstring-only routing measured 11/13 → 2/13 without it; v5 stays
  line-free as the A/B baseline). v8 drops that line again — its exit-ramps
  section now names `start_apply_coaching` with its cues, which v5/v6 did not,
  so the routing coverage moved rather than disappeared; `v7` —
  forks `v6` and resolves misheard subscription names against the
  registry, since the prompt's only prior garble guidance ("match the
  user's intent even if STT garbled words") was unbounded and the model
  failed both ways at once, refusing to guess on "Median, please." while
  over-reaching elsewhere. v7 also replaced the tool-call discipline block
  with an acting-vs-asking principle stating costs. The probe that tracked
  that gap was retired: it asserted "call no tool" when the user asks for
  more than a one-line extraction claim, which rewards the agent for not
  reading a source that is present; `v8` — forks `v7`,
  gives Reach mode a procedure (retrieve with `recall` before quizzing, one
  question at a time, never quiz on an empty search), caps spoken reply length
  after production measured v7 averaging 657 characters per reply against v6's
  424, and deletes two blocks describing inputs nothing injects — the session
  intent vocabulary, which has no injector, and the per-turn Profile/Topic card
  instructions, off by default since 0.46.7, now reduced to a presence test with
  an explicit "do not infer a card you were not given" guard.
  v8 also drops the `**Apply-asks:**` line v6 added — see the placement rubric
  below for the measurement that retired it; `v9` (production default) — forks
  `v8`, deletes its mandated end-of-turn closer ("end turns with either 'what
  stuck?' or a focused next move" — reported as a chatbot tic across 8+
  production sessions in two weeks) and replaces the spoken-length budget with
  a delivery-unit contract folded into the existing After-fetch and Voice-style
  sections: one idea, its reason, at most one specific, two or three sentences,
  then stop, with the rest queued rather than cut. Requires the primary
  backend's `reasoning_effort: high` in `config/models.yaml` — the same rules
  measured worse than the baseline at `low`; neither setting reverts alone.
  `v9` has since gained the layer that steers delivery by the sections
  `knowledge-pipeline`'s narrative carries — leading from `Delivery beats`,
  stating the remainder over `Load bearing claims`, and handing the choice back
  on the opening turn — plus markdown headings over its body. Those section
  names are contractual and the file's own design notes carry the measurements;
  read them before editing it.
  Set `MAIN_AGENT_PROMPT_LABEL=v8` to A/B the previous behaviour. Override via
  `MAIN_AGENT_PROMPT_LABEL`.
- **`extraction/`** — historical prompts for the extraction shape this repo
  used to run itself, in two generations: `v0_legacy.md` and `v1.md`–`v5.md`
  are the retired single-call, four-section prompt line (`v0_legacy` is the
  pre-2026-05-11 production prompt; `v1`–`v5` iterate on the section-name and
  Topic Card design that followed it); `narrative_v1.md` / `topic_card_v1.md`
  / `followups_v1.md` are the three-call shape that replaced it. Extraction
  now happens inside knowledge-pipeline's `POST /v1/extract` service, which
  owns and picks its own prompts; `services/agent/src/agent/tools/_common.py`
  calls `get_prompt` zero times. The only remaining reader is
  `packages/eval/src/eval/ab_tests/extraction/`, which loads any label in
  this family for offline A/B prompt-iteration — including the retired
  `v0_legacy`–`v5` line against itself, since the three-call shape is not
  currently in that harness's surface. `extraction_topic_card_prompt_label`
  still has one live read outside eval — `_common.py` stamps it onto
  `generator_version` when persisting a Topic Card — but that only records a
  label name, it does not load or run the file. `Settings` fields:
  `extraction_narrative_prompt_label` / `extraction_topic_card_prompt_label`
  / `extraction_followups_prompt_label` (defaults `narrative_v1` /
  `topic_card_v1` / `followups_v1`). The `"current"` meta-label for this
  family resolves to `extraction_narrative_prompt_label` only.
- **`session_summary/`** — the post-session summariser prompt that produces
  the 5-8 sentence recap stored on `sessions.summary`. Consumed by
  `services/agent/src/agent/memory/summarize.py` at module import. No
  automated check covers its constraints — the compliance checker that used
  to was deleted for scoring hand-written strings rather than any summary the
  prompt produced.
- **`articulation/`** — subagent prompts for the articulation ladder
  (user-produced paraphrase → transfer), where the USER articulates and the
  agent probes/confirms/corrects, never authoring the synthesis for them.
  `coach_v1.md` is the multi-turn apply-coaching instructions loaded by the
  `AgentTask` the main agent hands the live session to via
  `start_apply_coaching`; the coach receives Profile card + Topic card +
  thread tail but never the full content, and returns a structured outcome
  through its `finish_coaching` tool. Settings field:
  `articulation_coach_prompt_label` (default `coach_v1`).
- **`ask_about_content/`** — the single source-only instruction for the
  `ask_about_content` deep-dive tool. Consumed by
  `packages/core/src/core/grounding.py:compose_answer_instruction`
  (which appends the dynamic `Question:` tail), and by the
  `packages/eval/src/eval/grader_validation/verifier/` eval so it scores the
  prompt production ships. Labels: `v3` (default —
  `rendered_answer` is a SHORT on-question projection built only from the cited
  `statements` with no `[i]` markers in speech, and each statement is ONE atomic fact so
  the grounding judge scores facts in isolation), `v2` (same projection but
  bundles statements "one per main point" — kept for A/B), and `base_v1` (older
  free-narrative shape that leaked `[i]` markers into the spoken reply — kept for
  A/B). `v2` and `base_v1` are unchanged on disk since the `core.grounding.Claim` →
  `Statement` rename, so their prose still names a `claims` field the schema no longer
  has. Their citations do not vanish — `call_structured` binds the live schema, so the
  model emits `statements` whatever the prose calls them (verified 2026-08-24 through
  the production path) — but every rule in them that reasons about "claims" points at a
  name the schema does not use, and the effect on answer quality is unmeasured. Their
  design-notes headers carry that warning rather than being rewritten; read them as the
  historical record of each shape, not as maintained A/B arms. Settings field
  `ask_about_content_prompt_label`. The body carries both the source-only
  answering guidance AND the structured-emission tail (numbered `[i]` lines,
  fill `rendered_answer`, list atomic cited `statements`) — the tool always returns
  that structured `ContentAnswer`; the voice agent speaks only `rendered_answer`
  while statements/indices go to Langfuse tracing.


## Where an instruction belongs: tool description or main prompt

Both reach the model on every turn, so the same rule written in both places is
paid for twice and drifts twice. The split:

- **A tool's own description owns "when to call me."** The cue phrases, the
  arguments, what it returns, and which sibling tool to use instead. It travels
  with the tool, so it cannot drift from the signature, and a new tool arrives
  already documented without a prompt edit.
- **The main prompt owns what no single tool can know.** Policy across tools
  (which takes precedence when two could serve), policy against tools (when not
  to write at all), what to do when a tool returns nothing, and everything about
  how to speak.

**Duplicate a cue into the main prompt only on evidence, and record it.** The
default is that a duplicated cue is dead weight. Promote one only when a
measurement shows the description alone does not route, and write the numbers
next to the line so the next reader can re-test rather than re-argue.

**A duplication earned on one model is not permanent — re-measure it.** The
worked example is the `**Apply-asks:**` line:

| | |
|---|---|
| Added 2026-07-08 (`v6`) | Description-only routing fired **2/13** explicit apply-verb asks; with the prompt line, **12–13/13**, false positives 0/40. Clearly load-bearing. |
| Removed 2026-08-19 (`v8`) | Same probes, **8 runs green without it**, and `tool_names_not_spoken` 9/10. |

Nothing about `start_apply_coaching` changed. Two things around it did: the
model moved `gpt-4.1-mini` -> `gpt-5.6-luna`, and the prompt's exit-ramps section
grew its own cue list for the same tool, which is where the routing now comes
from. A duplication that is load-bearing under one model and one prompt shape can
become dead weight under another, so treat "measured necessary" as carrying the
date and the conditions, not as settled.

## File convention

One file per labelled version: `<label>.md` (e.g. `v1.md`, `v4.md`). The
label is whatever string appears in the relevant `Settings.*_prompt_label`
field (see `packages/core/src/core/config.py`).

Documentation may sit in a family directory, provided its filename is
ALL-CAPS (`WORKBOOK.md`, `README.md`). `discover_labels` skips those, so they
never become selectable labels — without that rule, setting a family's label
env var to a document's name would send the document to the model as the whole
system prompt. Version labels are never ALL-CAPS, so the two never collide.

A markdown design-notes header at the top of the file documents *why* this
version exists. Everything above the first `\n---\n` separator is metadata
and is stripped by the loader before the prompt reaches the LLM.

**HTML comments in the body are stripped too.** Write `<!-- ... -->` beside a
rule to question it — "do these two rules earn their place? build an eval, then
test whether dropping them breaks anything" — and the note stays with the rule
it is about instead of drifting into a header far from it. The model never sees
it. Use the header for what the file as a whole is doing, and a comment for a
question about one clause. Shape:

```
# v4 — add a structured Topic Card section

Two delta from `v3`.

**Changes:**

- ...

Everything below the horizontal rule is the prompt body. Everything above
it is design notes.

---

<PROMPT BODY STARTS HERE>
```

## Loader API

```python
from core.prompts import get_prompt

body = get_prompt("main_agent", "v1")          # explicit label
body = get_prompt("extraction", "current")     # resolves via Settings
```

`label="current"` resolves at call time via a per-family mapping in
`loader.py` — handy for eval CLIs A/B-ing against whatever production
runs. For `main_agent` and `session_summary` the mapping is the
obvious `<family>_prompt_label` field. For `extraction`, `"current"`
maps specifically to `extraction_narrative_prompt_label` (the
load-bearing tool-result call of the three); callers that need the
topic-card or followups label resolve those Settings fields directly.
The loader doesn't cache: every call re-reads `settings` (so test
monkeypatching is observed immediately) and re-opens the file (each
~5KB read is invisible at the call rates this surface sees — agent
loads once at import, eval harness loads tens of times per run).

`get_prompt` refuses any label `discover_labels` does not return — a file
existing on disk is not enough. This is what stops a label env var pointed
at an ALL-CAPS documentation file (e.g. `MAIN_AGENT_PROMPT_LABEL=WORKBOOK`)
from being loaded and sent to the model as its entire system prompt; the
`KeyError` names whether the label has no file at all or is a file that
`discover_labels` filtered out.

## Versioning a prompt

Two states, and the suffix is the whole mechanism:

| file | state | may be edited |
|---|---|---|
| `v10_draft.md` | **draft** — being written, never a production label | freely |
| `v10.md` | **frozen** — shipped, an ablation baseline, a rollback target | **no** |

A file carrying `_draft` is mutable by definition; a file without it is frozen by
definition. There is no registry to consult and nothing to keep in sync.

1. Draft it as `<label>_draft.md` in the relevant family directory, with a
   design-notes header naming *what changed* and *why*.
2. Run whatever validation that family has, against both the draft and the label
   it forks (what that means per family is at the end of this section).
3. Ship it: `git mv` to `<label>.md` and flip the corresponding
   `Settings.*_prompt_label` (env or config default).

**Why frozen has to mean frozen.** A rollback target that moves is not a rollback
target. An A/B arm that moves does not measure what it claims. A result recorded
against a label that moves cannot be reproduced. Not a style preference:
`main_agent/v9.md` shipped on 2026-08-24 and was then edited on 2026-09-02,
2026-09-05, and 2026-09-13, so four different prompts have called themselves
`v9` and every result recorded against that name is ambiguous between them.
A probe went on asserting a behaviour a later `v9` edit had banned, passed
review because both files still said `v9`, and was deleted on 2026-09-07
rather than repaired. The 2026-09-13 edit only wrapped existing rules in
`<!-- policy_id: ... -->` HTML comments (stripped by the loader before the
model sees them, same as any other body comment) so `eval.merge_gates.ledger`
could bind each rule to the probes guarding it — the visible prompt text did
not change, but the file itself still did, on a label the rule above says
must not move.

**A further change opens the next draft — including a one-line fix, including an
urgent one.** There is deliberately no fast path that writes to a frozen file: a
rule with an exception for urgency has an exception every time it matters. Under
an incident the loop compresses rather than being skipped — open the draft, make
the one change, validate, ship.

**Freezing the text does not freeze what surrounds it.** A label pins this file's
prose, not the schema it fills, the model that runs it, or the code that calls it.
`ask_about_content`'s `v2` and `base_v1` are unchanged on disk and still name a
`claims` field the schema has since renamed to `statements` — frozen, and no
longer describing what they produce. Freezing buys reproducibility of the prompt
text; everything else about the run has to be recorded separately.

**And no check guarantees frozen-label immutability.** Everything downstream pins
a *label*, not a content revision — evals load whatever `get_prompt(family,
label)` returns at run time. Some edits are caught incidentally (`main_agent`
rules are captured with their own text in
`packages/eval/src/eval/merge_gates/ledger.yaml`, so editing one reddens that
file's committed diff), but nothing checks the general case. Closing it needs a
committed label-to-content-hash manifest and a test that fails when a listed
label's file moves. Until then, read a green result as evidence about the prompt
as it stands today, not as evidence the prompt has not changed.

**What "validate" means is per family, and for some families it means nothing
automated.** Find out which before trusting a label change: the eval surfaces and
what each one covers are indexed in
[`packages/eval/README.md`](../../../../eval/README.md), and a family absent from
it has no surface, so validating a draft there is a human read and nothing else.
`main_agent` is the one family with a full loop — when to draft, which evals run
at each step, how a probe is bound to the rule it guards — in
[`main_agent/WORKBOOK.md`](main_agent/WORKBOOK.md); read it before editing that
family.

## Adding a new family

1. Drop a new subdirectory + at least one `<label>.md`.
2. Add a `Settings.*_prompt_label` field on `Settings` (default to the
   initial label).
3. Register the family → field name mapping inside this package's
   `loader.py` (the loader looks it up to resolve `"current"`).
4. Update this README's families list above.

## Composer functions (also exported from this package)

`composers.py` contains pure functions that turn card/policy state into
compact system-message blocks appended to `ChatContext`. No I/O, no LLM
calls. They live here — rather than in `services/agent/` — so both the
production agent path and `eval.session_replays` import the same contract without
a circular dependency.

Public symbols re-exported from `core.prompts`:

- `compose_profile_card_message(card)` — Profile Card → system-message block
- `compose_topic_card_message(card)` — Topic Card → system-message block
- `select_response_policy(intent, *, topic_card, profile_card, topic_content_id)` → `ResponsePolicy` — **replay-only since v0.30.0;** used by `eval.session_replays.overrides.rotate_anchor` and the `ab_*__session` notebooks
- `compose_policy_message(policy)` — `ResponsePolicy` → per-turn directive string — **replay-only since v0.30.0;** production no longer injects policy at the live LLM call
- `ResponsePolicy` — frozen dataclass (`opening_angle`, `hook_anchor`, `next_move_type`, `topic_content_id`)
- `HOOK_ANCHOR_FALLBACKS` — priority tuple used by `select_response_policy` and `eval.session_replays.overrides.rotate_anchor`

## Assembly (single source of truth for message ordering)

`assembly.py` is the orchestration layer above the composers — it
produces the actual `list[Message]` objects that production and replay
both build `ChatContext` from. No I/O, no LLM calls, no side effects.

**Patchability contract:** all composer calls inside `assembly.py` go
through `composers.<fn>(...)` (runtime module-attribute lookup), never
through import-time bindings (`from .composers import compose_X`). Eval
notebooks patch `composers.compose_policy_message` to A/B anchor /
no-policy variants; an import-time binding would silently bypass the
patch. `ResponsePolicy` is the only symbol imported directly — it is a
type, not a patch target.

This is the single source of truth for what a `ChatContext` contains at
any point in a session. Both production paths and replay call into these
functions, so neither side reimplements the ordering logic:

- **Production paths:**
  `services/agent/src/agent/memory/context.py:build_chat_context` calls
  `build_session_prefix`; `inject_per_turn` calls `compose_per_turn_messages`.
  Policy injection was removed in v0.30.0; lens injection was removed in
  v0.31.0. `compose_policy_injection` and `compose_per_turn_block_canonical`
  are replay-only since v0.30.0.
- **Replay path:**
  `packages/eval/src/eval/session_replays/runner.py:build_messages` calls
  `assemble_full_context` (and `compose_per_turn_block_canonical` for the
  canonical ordering snapshot).

Public functions in `assembly.py` (also in `core.prompts` namespace):

- `build_session_prefix(summaries, timestamp_dt)` → `list[Message]` — builds
  the 1–2 session-static assistant messages (prior summaries + current
  timestamp) injected once at session start.
- `compose_per_turn_messages(*, topic_card, profile_card)` →
  `list[Message]` — mirrors what `inject_per_turn` appends each turn:
  Topic Card → Profile Card (empty / None slots dropped). Renamed from
  `compose_lens_path_messages` in v0.31.0 when the lens parameter was removed.
- `compose_policy_injection(policy)` → `Message` — **replay-only since v0.30.0.**
  Composes one Policy directive system message from a recorded `ResponsePolicy`.
  Production no longer injects policy at the live LLM call; this function
  rebuilds it from `sessions.db.policy_log` rows for A/B replay.
- `compose_per_turn_block_canonical(*, topic_card, profile_card, policy)` →
  `list[Message]` — **replay-only since v0.30.0.** Union of `compose_per_turn_messages`
  + `compose_policy_injection` in canonical replay order (Topic → Profile → Policy).
  The `lens_message` parameter was removed in v0.31.0.
  Production does not produce this list; replay uses it for a stable snapshot ordering.
- `assemble_full_context(prompt_body, session_prefix, history_turns, current_turn)` →
  `list[Message]` — assembles the full cumulative message list for one
  generation step: `[system prompt] + session_prefix + flatten(history) +
  current_turn`.

Supporting types also in `assembly.py`:

- `PriorSummary` — frozen dataclass (`started_at`, `summary`) passed to
  `build_session_prefix`.
- `Message` — `TypedDict` with `role` and `content` fields.

## Why this lives in `core/`

`core/` is the only shared package per CLAUDE.md's dependency rule —
`mcp/`, `agent/`, `knowledge/` never import from each other. Both prompt
families have at least one consumer outside `services/agent/`:
`extraction` is loaded by the eval harness today, and `main_agent` will
be once the queued `ab_tests/main_agent/` suite ships. The composer
functions are similarly shared: the production agent and `eval.session_replays`
both need them. Living in `core/` lets all callers in
`services/agent/`, `packages/eval/`, and future scripts reach the same
files without circular imports.
