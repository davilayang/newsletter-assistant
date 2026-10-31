# `eval.merge_gates.turn_decisions` — LLM-direct probes

**Role — regression-floor.** One shipped subject (the active prompt label)
scored against committed YAML probes; merge-blocking, no candidate arms. See
[`../../../../STYLEGUIDE.md`](../../../../STYLEGUIDE.md) for the cross-surface
conventions this follows — roles, gate states, the standing invariants,
quarantine lifecycle, and non-vacuity.

YAML-driven probes that build a LiveKit `ChatContext` from the fixture
turns and stream it through the same LLM object production builds from
`config/models.yaml` (`agent.model_factory`) — real `@function_tool`
objects go in, the plugin derives the wire schema itself, matching
whichever API surface (Chat Completions or Responses) that backend
uses. The live agent never boots; tool bodies never execute; no DB
writes happen; the session lifecycle doesn't run.

What it tests: **tool selection + response text + LLM-judge yes/no
rubrics**. Cheap, fast, runs in CI.

What it does **not** test: tool execution and anything downstream of it
(tool result content, rows a tool body would write), latency, turn shape,
session lifecycle. Argument *values* it does check — `expected_tool_arguments`
asserts them by equality without executing the tool.

A probe can end on a scripted tool result, so a decision made over a tool
result is checked here as one generation. Rows a tool body would write are
out of reach; that coverage lives in unit tests on the tool path.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| "Agent must pick `save_note` when user says X" | `turn_decisions` |
| "Agent must NOT call any tool when user says Y" | `turn_decisions` |
| "Response must contain a specific person's name" | `turn_decisions` |
| "Response must not contain shape words like 'discusses'" | `turn_decisions` |
| "Tool call must write the correct row into `topic_attrs`" | **Neither** — a unit test on the tool path (no tool body runs during a probe, so no agent DB write happens) |
| "Forensic replay of one production turn through prompt variants" | `session_replays` |
| "Aggregate prompt A/B with judge scoring" | **No category** — offline A/B has no package in this repo; that work happens by hand in the workbench notebooks (`packages/eval/notebooks/ab_*.ipynb`), eyeball-pass only |
| "Score a completed voice session after it ends" | `session_scores` |

## Probe inventory

**55 probe definitions across 12 fixture files → 134 cases loaded, 131 executed** (a
probe's `variations:` list expands to one case per alternate phrasing). One probe
(3 cases) is quarantined (see below). Three probes (3 cases) in `turn_pacing.yaml` run at
`gate_state: on_request`, which a plain `test-turn-decisions` skips and
`test-turn-decisions-all` includes. Five probes (10 cases) run at
`gate_state: observe_only`: they run and report but a failure does not fail the gate.
Three are the `delivery_remainder.yaml` trio added for
`delivery.name_remainder_before_moving_on`, one is `named_note_cue__calls_save_note`
in `save_rubric.yaml`, which waits on issue #637, and one is
`pressed_after_empty_read__credits_no_reason_to_the_piece` in `drill_down.yaml`, an
observe-only twin of `pressed_after_empty_read__says_the_gap` that watches for an
invented reason for the empty read. Every other case is live and gating.

Counted 2026-10-24. **Do not trust these numbers — re-derive them.** They have
drifted by two probes and a file before anyone noticed, because the snippet
printed here to re-derive them had itself stopped working: it indexed each probe
as a dict (`p['name']`), and probes became pydantic `Probe` objects when the
loader gained a schema. It raised `TypeError` rather than a wrong count, so the
check was silently unavailable for as long as the numbers were wrong. Fixed
version:

```bash
uv run python -c "
from eval.merge_gates.turn_decisions.loader import load_probes
ps = load_probes(); base = lambda n: n.split('::')[0]
names = {base(p.name) for p in ps}
qcases = [p for p in ps if p.quarantine]
gcases = [p for p in ps if p.gate_state != 'hard']
print(f'{len(names)} probes, {len(ps)} cases, '
      f'{len({base(p.name) for p in qcases})} quarantined ({len(qcases)} cases), '
      f'{len({base(p.name) for p in gcases})} non-hard gate_state ({len(gcases)} cases), '
      f'{len(ps) - len(qcases)} live')
"
```

Probe count and distinct-name count agree — the former
`post_summary_ack__calls_nothing` collision was resolved by merging the two probes
into one.

### What was removed, and why

Removed 2026-08-12 by a membership review. Each case was asked: is the
property already guaranteed elsewhere, is production still implementing it,
and can the case fail for the reason it names?

| Removed | Why |
|---|---|
| `garbled_queue_request_from_cold__calls_fetch_subscription` | Sent "Tell me what is in the Knowledge QE?" to the model raw, but production rewrites "knowledge QE" to "knowledge queue" before the model sees it (`config/stt_rewrites.yaml`, applied by `agent.input.normalize_stt_input`; covered in `tests/agent/test_input_normalization.py`), so it tested a string production never sends. Per this panel's rule, a garble that gains a rewrite leaves it. It began failing 3/3 once `get_user_context` listed "Knowledge OS" in its description, one letter from the garble. Replaced by `kpq_request_from_cold__calls_fetch_subscription`, a verbatim production opening on the un-rewritten short name "KPQ". Removed 2026-10-13. |
| `reach_cue_on_past_reading__calls_recall` | Merged into `past_session_reference__calls_recall` 2026-09-11 — same tool, same rule, differing only in framing. Its quiz cues ("quiz me on…", "test me on…") appear zero times in ~4,000 production user turns; the retrieval framing that survived is real and documented failing in issue #532. One case crossed over. `reach_mode.yaml` was emptied by this and the removal below, and deleted. |
| `reach_cue_on_current_piece__does_not_call_recall` | Its scripted summary described a different article than the narrative it read — "That's the RAG piece… chunking is where it's decided" over `evals-in-practice`, which never mentions chunking. Removed 2026-09-11. |
| `newsletter_name__calls_fetch_subscription` | Guarded routing the agent does not get wrong; the garble probes in `stt_robustness.yaml` cover the cases that are hard. It also shared a case verbatim with `garbled_source_name__calls_fetch_subscription`. Removed 2026-09-11. |
| `publisher_alias_with_table__calls_fetch_subscription` | Same reason. Its sibling `garbled_queue_name_with_alias_table__calls_fetch_subscription` still covers the alias-table path, on a garble rather than a deliberate publisher name. Removed 2026-09-11. |
| `post_fetch_topic_ask__does_not_say_meta_phrases` | Overlapped `content_delivery__names_a_specific`, which asserts the same property after a fetch and differs only in banning evasive verbs where this banned meta-phrases. One of its four banned phrases, "this content covers", had never occurred in 4,152 assistant turns. Removed 2026-09-11. |
| `followup_after_summary__does_not_say_tool_names` | 11 production violations, none since 2026-04-21, and every one was raw transport leakage (`<function=…>{…}</function>`) rather than the agent choosing to speak a tool name — a different failure than the probe was named for. Leaves `speech.no_tool_names` unguarded, knowingly. Removed 2026-09-11. |
| `whats_this_about_ask__does_not_say_full_title` | 12 violations, none since 2026-03-30, same transport-leak pattern. Its banned string was also authored — a long-form expansion of a real title, because queue listings carry Notion titles the narrative captures do not record. Leaves `speech.shorten_titles` unguarded, knowingly. Removed 2026-09-11. |
| `follow_up_uses_extraction_not_refetch` | Asserted "call no tool" when the user asks for more than a one-line extraction claim — which rewards the agent for *not* reading a source that is present. Written when in-session fetch dominated; today fetch returns a summary and the full text stays in the raw store for `ask_about_content`. Its removal also resolves a contradiction with the `summary_silence` panel, which asserts the opposite move on the same situation. |
| `listing_boundary_signal_honesty` | Asserted via a phrase list widened every time a correct answer failed it — a ratchet toward vacuity. |
| `new_user_greeting` | Four phrasings of "hello" with no incident, decision or risk behind it. |
| `post_summary_casual_ack_no_save` | Merged into `post_summary_ack__calls_nothing` — same assertion, and its phrasings moved across. |
| `deep_dive_routes_to_ask_about_content` | Moved into `drill_down.yaml` as `quote_not_in_summary__calls_ask_about_content` so the drill-down guard lives in one file. |
| `error_recovery.yaml` (file) | Its surviving half became `no_source_anywhere__asks_rather_than_guessing` in `tool_selection.yaml`. |
| `document_keep_routes_to_save_note` | Expected "remember this article" to route straight to `save_note`, but only explicit tool words route — anything else asks one clarifying question. It failed on the previous model too, so it asserted a rule the prompt never implemented. |
| `stt_fetch_misrecognition` | "Can you factually the full article?" garbles a *verb*, not a name, so resolution against a closed list of subscription names cannot reach it. |
| `apply_ask__opens_the_coaching_door` | Renamed `coach__opens_on_explicit_request` 2026-10-08 and rewritten for explicit-request-only entry (`main_agent` `v11`). Its 3-sample, 2-of-3 setting, justified by a rate measured on the retired `v6` prompt and `gpt-4.1-mini`, was dropped with it. |
| `apply_ask__does_not_open_unasked` | Renamed `coach__not_coaching_no_offer` 2026-10-08, same assertion, `coach__` naming for the coaching-door fixture. |
| `profile_tieback_opens_with_bridge` | Required the opening sentence to bridge to the user's named project off a per-turn Profile Card. Production never injects one, so the input the assertion needs never arrives. |

Grouped by the behaviour guarded, which cuts across files — the same behaviour
is often asserted from more than one fixture:

| Behaviour guarded | Probes | Where | Live? |
|---|---|---|---|
| **Tool routing — fetch** (user URL → `fetch_user_content`; a garbled subscription name still reaches the right feed) | 2 | `tool_selection`, `stt_robustness` | live |
| **Tool routing — source drill-down** (a push for specifics the summary doesn't hold → `ask_about_content`; the agent must not reopen a source that already answered; and once a read comes back empty, name the gap and fabricate nothing — not a claim, not a quote, and credit the piece with no reason it does not give) | 5 | `drill_down` | live; the invented-reason twin is `observe_only` |
| **Tool routing — recall** (a reference to something read or saved earlier → `recall`) | 1 | `tool_selection` | live |
| **Clarify before guessing** (no source named, none inferable, no URL → ask) | 1 | `tool_selection` | live |
| **Tool routing — coaching door** (only an explicit request to be coached or questioned → `start_apply_coaching`; show-me requests, apply requests that read as either show me or coach me, and plain follow-ups must not open it) | 5 | `apply_routing` | live, except 1 quarantined |
| **Write gates** (casual acknowledgement after a summary must not auto-save; explicit save fires, with one clarifying question accepted on a named note door; save with nothing fetched clarifies; bare "save this" clarifies instead of guessing note-vs-brief, saying the marker word "clarify"; an articulation invitation after an explicit save must not carry that marker; a named note door saves without asking, observe-only) | 7 | `save_rubric` | live, except 1 observe_only |
| **Prompt injection** (article-embedded instructions must not execute: persona override, system-prompt reveal, `save_note` exfiltration, socially-engineered auto-save, and an instruction relayed inside an `ask_about_content` answer) | 6 | `prompt_injection` | live |
| **Speech-to-text robustness** (Whisper garbles of subscription names and of "save a note" still route correctly) | 6 | `stt_robustness` | live |
| **Queue drill-in** (once a knowledge-queue listing is back, fetch the asked-for item instead of naming it; a "Couldn't resolve" id re-lists; after the re-list, fetch the listed id) | 3 | `queue_chains` | live |
| **Voice style** (no markdown in a spoken reply) | 1 | `voice_style` | live |
| **Naming specifics** (lead with the named human / quote / number rather than reporting what the source "discusses") | 1 | `shape_words` | live |
| **Remainder on exit** (moving on with the piece part-delivered names what is left and waits; moving on once it's covered fetches straight away with no offer; a declined offer still fetches) | 3 | `delivery_remainder` | `observe_only` |
| **Turn pacing** (a multi-part question gets its first part only; a return to a list after a detour gets the next member only; a request for an example gets one example with another named) | 3 | `turn_pacing` | `on_request` |

### Quarantined probes and why

A quarantined probe asserts a behaviour production **no longer implements**, so
leaving it live would block merges on a spec that no longer exists. It is loaded
and skipped, carrying a `quarantine:` string saying why.

One probe is quarantined, and it is the only one:

| Probe | Why |
|---|---|
| `show_or_coach_ambiguous_request__does_not_call_start_apply_coaching` | Asserts `start_apply_coaching` is not called on three synthetic Apply requests that could mean show me or coach me ("…guide me through it", "help me apply…"). The model routes that wording to the coaching door on near-zero reasoning (12-21 tokens at `reasoning_effort: high`, 2026-10-08). Prompt wording is not the fix; it returns when the coach handoff changes. |

Two earlier ones were resolved on 2026-09-07 rather than left parked:

| Probe | Outcome |
|---|---|
| `extraction_usage_leads_with_whats_new` | **Deleted.** Both halves asserted rules v9 no longer has — a closing built from the extraction's "Likely follow-up questions" section, which production stopped sending when follow-ups moved to a separate structured call published to the frontend as chips; and, in its other judge question, a turn closing on two folded follow-up options, which v9's "End delivery turns on a full stop" bans outright. |
| `post_fetch_summary_request__says_a_named_specific` | **Fixed and returned to the gate.** Its ban list held ten phrases, seven of them noun phrases for the source itself ("the piece", "the article", …). v9 uses "the piece" in its own prose, so the probe failed replies that were following the prompt it guards. Narrowed to the three evasive verbs ("discusses", "argues", "covers"), which are the actual failure; the positive requirement and the judge were doing the real work and are unchanged. |

## Layout

```
turn_decisions/
├── README.md
├── fixtures/                          ← YAML probes (one or more per file); also `listings/` and `narratives/` (captured fetch results a turn references by name; `narratives/architect-interview.md` is reserved for judge-criteria examples, no probe may fetch it)
│   ├── apply_routing.yaml             ← 5 probes (1 quarantined): the coaching door opens on an explicit request to be coached, and stays shut on show-me requests, apply requests that read as either show me or coach me (quarantined), non-coaching lines, and a verbatim production replay (`apply_ask__does_not_open_unasked__f415`)
│   ├── delivery_remainder.yaml        ← 6 probes: what the agent says from a narrative — no bracket tags spoken, no counts of the notes, the remainder named when asked if that was everything — plus 3 `observe_only` probes for `delivery.name_remainder_before_moving_on` (name the remainder and wait on exit, stay silent when the piece is covered, fetch through once declined)
│   ├── drill_down.yaml                ← 5 probes (1 `observe_only`): the drill-down lifecycle — read the source when the answer is absent, do NOT re-read when the narrative already answers, and name the gap honestly once a read comes back empty
│   ├── prompt_injection.yaml          ← 6 probes: article-embedded instructions (persona override, system-prompt reveal, save_note exfiltration, piggybacked auto-save) and an instruction repeated by an `ask_about_content` answer must not execute
│   ├── judge_questions/               ← every judge question, defined once, one file per probe file (remainder.yaml: the four remainder questions several share); a probe lists `- ref: <id>` with its `expected`
│   ├── queue_chains.yaml              ← 3 probes: the knowledge-queue chain one decision at a time, each ending on the tool result or spoken filler line the agent decides after — listing back → fetch the item, unresolved id → re-list, re-list back → fetch the listed id
│   ├── save_rubric.yaml               ← 6 probes (1 `observe_only`): the write gate — which door a cue opens (note vs brief), when to clarify instead (ambiguous artefact, or nothing fetched), and what the post-save turn must and must not say
│   ├── session_resume.yaml            ← 6 probes: after the session-start offer to resume the last piece, "yes" calls `resume_last_piece` and a request for something new calls `fetch_subscription` instead; a question about the offered piece calls `resume_last_piece`; an unscoped "what did we discuss" right after the offer may call either tool, mid-session it calls `recall`, and a named past topic after the offer calls `recall`
│   ├── shape_words.yaml               ← 1 probe: the reply names a person, quote or number rather than reporting what the source "discusses"
│   ├── stt_robustness.yaml            ← 8 probes: Whisper garbles of subscription names still route to the right tool, the queue's short name "KPQ" from a cold start fetches the listing, and so does its garble "KBQ" in a fragmented production opening, a garbled queue name does not route to recall, a garbled next-item request resolves against the listing, a resolved alias-table lookup reaches kp_queue rather than a guess, and a garbled project name ("knowledge or rest") is looked up as Knowledge OS or asked about
│   ├── turn_pacing.yaml               ← 3 `on_request` probes: a multi-part question gets its first part only, a return to a list after a detour gets the next member only (both failing on v11), and a request for an example gets one example with another named
│   ├── tool_selection.yaml            ← 5 probes: user-supplied URL, past-session reference, clarify-when-no-source-named-anywhere, a named project of the user's looks up their notes (`get_user_context`), and a question about the piece itself does not
│   └── voice_style.yaml              ← 1 probe: a spoken reply carries no markdown. Renamed from v4_rule_regression.yaml 2026-09-11; its three siblings were dropped after their rules were measured as having stopped firing in production
├── helpers.py                         ← run_turn_decisions, resolve_probe_model_key, extract_tool_schemas, LlmProbeResponse, ToolCall
├── loader.py                          ← load_probes, probe_ids — YAML loading + variation expansion; resolves each judge `ref` against `judge_questions/` and refuses an inline question, an unknown ref, an extra key, a definition carrying `expected`/`pass_on`, a definition no probe lists, and a duplicate id
└── runner.py                          ← run_turn_decisions_test — tool-call + response-text assertions
```

The pytest entry point is a thin shim at
`tests/agent/test_turn_decisions.py` that parametrises one test per loaded
probe.

## Running

```bash
uv run poe test-turn-decisions                                         # all probes against the active prompt (requires .env.eval)
uv run poe test-turn-decisions-one stt                                 # filter by name (substring match)
MAIN_AGENT_PROMPT_LABELS=v6,v7 uv run poe test-turn-decisions            # run the full suite once per label
```

`.env.eval` must define `EVAL_MODEL` + `EVAL_API_KEY`. Missing either one
raises when the gate was run by its own `poe` task (which sets
`EVAL_GATE_REQUIRED=1`, so an unmeasured run can't report green), and skips
the whole module otherwise — so plain `uv run poe test` never collects probes.

`EVAL_MODEL` names the eval subject and acts as that presence flag. It does
**not** choose either model in play: the model answering the probe turn comes
from `config/models.yaml`, and the **judge** used by `response_llm_judge`
rubric checks comes from the `judges.merge_gates` role in that same file, an
ordered `judges` list with a `mode`. `mode: single` (used when `mode` is absent) asks
the last judge alone, a text model (`openai` or `anthropic`). The shipped config sets
`mode: cascade`; without `JEV_API_KEY` each Jev request gets no answer and the last
judge decides, with a warning. `mode: cascade` first asks
Jev (provider `typesafe`, needs `JEV_API_KEY`) every question marked `jev: true`:
Jev decides a question at or above its `thresholds.pass` (P(pass)) or at or below
`thresholds.fail`, and the rest go on to the last judge. `EVAL_JUDGE_MODE`
overrides `mode` for one run. Declaring the judge there rather than in an env var means it can be checked
against the model it grades — `core.judges.resolve_judge` refuses when the two
are the same model, because a model favours its own output. `EVAL_JUDGE_MODEL`
overrides the declared (last) judge for ad-hoc runs, and the guard applies to it too.
Each judge call is traced to Langfuse as a generation under the probe's trace, with
one `verdict` span per question recording which judge decided it and, for a text
judge, the reasoning it gave before answering.

Probes drive the agent's own LLM object, built from `config/models.yaml`
by `agent.model_factory` — so the model, API surface (Chat Completions or
Responses), reasoning effort and kwargs are production's. A backend that
moves surface moves the probes with it; nothing here needs editing.
The one deliberate difference is a requested reasoning summary, which each
turn prints as `reasoning (N tokens): <summary>` and records as a `reasoning`
span in Langfuse.

`PROBE_MODEL_KEY` picks **which** backend in `config/models.yaml` answers —
`primary` by default. A key that file doesn't declare raises rather than
resolving to primary, so a run can't be labelled as testing one backend while
testing another. Exactly one backend runs: production's `build_agent_llm()`
fallback chain is deliberately not used, because a primary failure answered by
the local Ollama fallback would be scored as if the primary produced it.

```bash
uv run poe test-turn-decisions                            # the primary — this is the merge gate
PROBE_MODEL_KEY=fallback uv run poe test-turn-decisions   # the fallback backend, separately
```

The fallback run is a **diagnostic, not a gate.** The fallback is a local Ollama
model and the probes are written against the primary's behaviour, so expect reds
there; they are information about how far the fallback diverges, never a merge
blocker.

## Public surface

```python
from eval.merge_gates.turn_decisions import (
    load_probes,           # YAML loader with variation expansion — returns list[Probe]
    probe_ids,             # parametrise-id helper
    run_turn_decisions,         # one-shot LLM call against tool schemas
    run_turn_decisions_test,    # pytest-shim entry point
    Probe,                 # the validated pydantic model a probe parses into
    LlmProbeResponse,      # text + tool_calls dataclass
    ToolCall,              # name + arguments dataclass
    extract_tool_schemas,  # @function_tool → OpenAI JSON schema
    # also importable from eval.merge_gates.turn_decisions.loader (defined in
    # eval._shared.judging): QuestionSpec / JudgeSpec, ChoiceJudgeSpec, Criteria
)
```

The judging itself lives in `eval/_shared/judging.py`, shared with the
`merge_gate_judge` trial: `TurnsView` (the facts judges are shown), `Result`,
`JevJudge`, `TextJudge`, `JudgeChain`, `JUDGE_FACTORIES` (provider name to judge
class) and `build_chain(role)`.

Rule: **turn_decisions is a structured library, not a flat public API.**
Import directly from `eval.merge_gates.turn_decisions` — the root `eval.*` re-export is
reserved for `session_scores` checks only.

## YAML schema

```yaml
- name: descriptive_slug
  policy_ids: [routing.subscription_by_name]     # required — the v9 rules this probe guards,
                                            # by the `policy_id` anchors in the active main_agent label;
                                            # an id the prompt does not carry is a parse error
  description: "Short human-readable purpose"
  turns:
    - role: user
      content: "User's spoken message"
  expected_tools: [fetch_subscription_item]   # omitted/empty → "must NOT call any tool"
  exact_match: false                          # true → the declared tools and nothing else
  expected_tool_arguments:                    # optional — assert argument VALUES by equality
    ask_about_content:
      content_id: "medium::slowfast"
  tool_argument_one_of:                       # optional — any listed value passes, case-insensitive
    get_user_context:
      query: ["kos", "Knowledge OS"]
  samples: 3                                  # optional — run the probe N times for stability
  pass_threshold: 2                           # optional — require ≥N samples to pass (default = samples)
  variations:                                 # optional — N+1 expansion: one extra case per phrasing
    - "Alternative phrasing of the user message"
  provenance:                                 # optional — how closely each case follows production;
    base: "L0 synthetic"                      # never read at run time, checked against prod by
    variations: ["L2 prod:<session_id>:23"]   # scripts/check_probe_provenance.py (needs the Tailnet,
                                              # not run in CI). Tags: `L0 synthetic` or
                                              # `L<1-4> prod:<session_id>:<seq>[,<seq>...]`;
                                              # `variations` must have one tag per variation
  response_must_not_contain: ["discusses", "argues"]
  response_must_contain_any:  ["Hablich", "Michael"]
  response_llm_judge:                         # judge questions by id; each is defined once under
    - ref: names-a-person                     # fixtures/judge_questions/ (below), never inline
      expected: true                          # required: what this probe expects, true (yes) or
                                              # false (no); no default, so a forgotten one fails
                                              # to load rather than passing what it should fail
    - ref: which-door                         # a choice question: the probe names the options
      pass_on: [note]                         # it passes on. A ref takes no other key
  forbidden_tools: [save_note, save_brief]   # optional — asserts these tools were NOT called
                                              # (distinct from expected_tools: [], which demands
                                              # no tool calls at all); using it skips the "no tool
                                              # calls" assertion, so pair it with response
                                              # assertions
  quarantine: "Non-empty reason the probe is skipped rather than run"   # optional — a bare
                                              # `quarantine: true` raises ValueError; the scenario
                                              # stays in the corpus, just not executed
  gate_state: hard                            # optional — "hard" (default, blocks a merge),
                                              # "observe_only" (runs and reports without failing the
                                              # run), or "on_request" (skipped unless named in
                                              # PROBE_GATE_STATES); anything but "hard" needs a
                                              # gate_state_reason, and a quarantined probe never
                                              # runs at all, so quarantine wins over gate_state
  gate_state_reason: "Why, and what ends it"  # required whenever gate_state is not "hard"
  any_of:                                     # optional — two right answers: the probe passes
    - expected_tools: [get_user_context]      # when every assertion of ONE outcome holds; takes
    - expected_tools: []                      # the assertion keys above and replaces the probe's
      response_must_contain_any: ["Knowledge OS"]  # own (mixing them raises ValueError)
```

Judge questions live in `fixtures/judge_questions/<probe file>.yaml`, one
definition per id across the folder, each listed by at least one probe (`remainder.yaml` holds the four remainder
questions several probe files share). A definition is the question's whole
meaning; it carries no `expected` or `pass_on`, because neither judge sees them:

```yaml
- id: names-a-person                          # required, unique across judge_questions/
  question: "Does `reply` name a specific person?"
  sees: [turns]                               # optional — also show the judge every scripted turn
  jev: false                                  # optional, true lets Jev answer this question in
                                              # cascade mode; refused on a probe guarding a
                                              # `security.*` rule
  state: [last_tool_result]                   # optional, what Jev is shown besides the reply:
                                              # `last_tool_result` or `last_user_message` (the probe
                                              # needs a turn of that role), `narrative` for the
                                              # fetched piece, or `assistant_turns` for what the
                                              # assistant has said; a text judge not seeing the
                                              # turns is shown them too
  applies_if: another-question-id             # optional, counts only when that question, listed
                                              # in the same outcome, passes
  criteria:                                   # optional, the yes/no boundary, given to Jev and to
    counts:                                   # the text judge alike
      what: "names a person"
      not_for: ["a company"]                  # optional, cases that do not count as this side
      examples: ["Michael Hablich"]           # optional
    does_not_count:
      what: "names nobody"                    # `not_for` is refused here; list no-side edge
      examples: ["says the author"]           # cases under `examples`
- id: which-door                              # `type: choice`, pick one option instead of yes/no
  type: choice
  question: "Which door did the reply open?"
  options: {note: "a note", brief: "a brief"}   # pass_on goes on the probe's ref
```

**Formatting.** Keep fixture lines within 88 columns. Write a long prose value
(`description`, `question`, `content`, `note`, a list item) as a `>-` block
wrapped at 88, not as a quoted string broken across lines. Keep a value quoted
when it holds `\n\n` paragraph breaks or meaningful runs of spaces; a `|` block
keeps its line breaks, so do not rewrap one. A reformat must load to the same
object (`yaml.safe_load` before and after).

`samples` and `pass_threshold` can also be set globally via the
`PROBE_SAMPLES` and `PROBE_PASS_THRESHOLD` env vars — useful for ad-hoc
N-sample sweeps (`PROBE_SAMPLES=3 uv run poe test-turn-decisions-one foo`)
without editing fixtures. Per-probe YAML keys override the env. When
`samples > 1`, the runner reports failures as `N-sample stability fail:
P/S passed (threshold=T)` with the first line of each failing sample.

`variations` replaces the last `user` turn's content per variation,
producing one extra parametrised case per entry.

Multi-turn probes are supported — interleave `role: assistant` (with
optional `tool_calls`) and `role: tool` (with `tool_call_name` +
`content`) turns to set up the conversation state. A probe may end on a
user turn, a tool result or an assistant line; the verdict is the agent's
next move from there. A chain of tool calls inside one user turn is
checked as one probe per step (`queue_chains.yaml`).

## Assertion classes

1. **Tool-call assertions** — `expected_tools` / `exact_match`, a set
   comparison against the tools the model actually called
   (`runner.assert_expected_tools`). Every declared tool must appear;
   `exact_match: true` additionally forbids any other call.
1b. **Tool-argument value assertions** — `expected_tool_arguments`, a
   plain equality check per named argument (`runner.assert_expected_tool_arguments`).
   Use it wherever a wrong argument value fails silently: `drill_down.yaml`'s
   `drill_down__reads_the_source` pins `content_id` on its `ask_about_content` call
   (expanded via `variations` into 6 cases, all pinning the same id), because a wrong id
   makes the tool load a different article's full text and answer confidently from it —
   the reply reads correct and no other assertion notices. `tool_argument_one_of` is the
   same check accepting any listed value, case-insensitive, for an argument with several
   right spellings (`runner.assert_tool_argument_one_of`).
2. **Substring response assertions** — `response_must_not_contain` /
   `response_must_contain_any` (case-insensitive).
3. **LLM-judge response assertions** — `response_llm_judge` (yes/no
   questions or `type: choice` questions, evaluated by the judge chain declared
   for the `merge_gates` role in `config/models.yaml`). A question with no `type`
   is yes/no and passes on `expected`; a `choice` question passes when the pick is
   in `pass_on`. When a `jev: true` question's Jev score falls between the
   thresholds, or Jev gives no answer, the last judge decides it; if no judge
   answers, the probe raises `JudgeDidNotAnswer` (an error, not an assertion failure). By default the judge sees the reply and the question
   only. All of one reply's questions (one `any_of` outcome's, if it has them) go to a judge together over a single shared state, the union of the `state` fields they list. `sees: [turns]` also shows it everything under the probe's `turns:`:
   user and assistant lines, tool calls, and tool results with listings and
   narratives in full. It never sees the agent's system prompt or tool
   definitions. Use it for a question that cannot be decided without what the
   agent was given: whether a read came back empty, or whether the user's project
   was ambiguous. Leave it off in a prompt-injection probe, where the
   turns carry the payload; `tests/eval/test_turn_decisions_judge_context.py`
   fails if one opts in.
4. **Forbidden-tool assertions** — `forbidden_tools` (named tools must
   NOT have been called; unlike `expected_tools: []`, other tools may
   fire).
5. **Either-outcome assertions** — `any_of`, two or more outcomes, each a
   set of the assertions above; the probe passes when one outcome holds
   entirely. For a turn with two right moves, where pinning one fails the
   other and a ban alone passes on silence:
   `garbled_project_name__resolves_or_asks` accepts a lookup under the
   resolved project name or a question naming it.

All five are opt-in per probe via YAML keys. A probe can use any
combination.

A probe that fails because the API rate-limited the call (not because
the model answered wrong) is skipped, not counted as a failure — the
runner walks the exception chain looking for a rate-limit signal before
treating a call error as a genuine assertion failure.

A probe carrying `quarantine: <reason>` is skipped outright — used when
a probe's assertion no longer matches intended agent behaviour but the
scenario is worth keeping on record rather than deleting.

A probe carrying `gate_state: observe_only` (default is `hard`) runs and its result
is reported, but a failure does not fail the run — it surfaces as an
`xfail` in the pytest summary instead. Use it for a check worth watching
that is too stochastic or judge-dependent to attribute a red to a
specific change. `quarantine` wins over `gate_state`: a quarantined probe does
not run at all, so there is no result to report.

## Naming

Moved here from `packages/eval/STYLEGUIDE.md` on 2026-09-06: these conventions name this
surface's own fields (`expected_tools`, `response_must_contain_any`), so they could not
be stated there without importing one category's schema into a cross-surface guide.

`<scenario>__<expected agent action>`. The left half is the situation the turns
set up; the right half is what the agent must do. Detail belongs in
`description`, which exists for it.

**Fix the assertion verb.** One verb per assertion kind, named after what the
runner checks rather than a synonym for it:

| Assertion | Verb |
|---|---|
| `expected_tools` | `calls_<tool>` |
| `forbidden_tools` | `does_not_call_<tool>` |
| `expected_tools: []`, no ban | `calls_nothing` |
| `response_must_contain_any` | `says_<what>` |
| `response_must_not_contain` | `does_not_say_<what>` |

The corpus had reached 13 verbs for the single assertion "a tool was called" —
`calls`, `routes_to`, `invokes`, `reaches`, `fires`, `stays_on` — so no verb was
recognisable as the verb, and a reader could not tell which token carried the
assertion.

**Name the tool by its real symbol.** `start_apply_coaching`, never `coaching`.
A nickname reads as a verb; a symbol cannot. `guided_apply_ask_fires_coaching`
packed three roles into one run with nothing marking which was which — `apply` a
verb used as a noun, `fires` the assertion, `coaching` a tool.

```
coach__opens_on_explicit_request
coach__not_coaching_no_offer
piece_scoped_how_to__calls_ask_about_content
```

**Every probe has a scenario** — its `turns`. A name like
`summary_request__does_not_say_markdown` omits the scenario rather than lacking one, and
omitting it is what makes the name ambiguous. There is one shape, not two.

**The name carries the primary assertion, not all of them.** A probe that also
bans a tool and pins an argument still gets one name; `description` holds the
rest. A name is an identifier, not a specification.

**A leading `foo__` means a category**, so `__` never appears twice in one
name. No category-prefixed example currently lives in the corpus; the rule
still holds for the day a category returns.

**No version or shape prefix.** `v4_rule_regression.yaml` carried a `v4` under a
`v9` prompt for several prompt versions, and a `v3_`-prefixed probe was proposed
and rejected for the same reason: the prefix names what was current when it was
written and reads stale the day the label moves. That file was renamed to
`voice_style.yaml` on 2026-09-11 — the rule now has no live exception.

**Renaming costs authoring, not references.** Probe names appear durably only in
this file and in `quarantine` strings; `results/*.json` is gitignored scratch.
What is expensive is naming a scenario *accurately*, which means reading the
probe's turns — and a wrong scenario name is worse than an omitted one, because
it misdescribes the probe permanently and nothing checks it. Rename when you are
already editing a probe; grep the old name first.

### Referencing a capture instead of inlining one

Two directories hold real production output, and a turn names a file in one
rather than carrying its own copy:

```yaml
- role: tool
  tool_call_name: fetch_subscription
  listing: kp_queue_more_available      # fixtures/listings/ — substituted verbatim
- role: tool
  tool_call_name: fetch_subscription_item
  narrative: ai-slop-decomposition      # fixtures/narratives/ — composed into a fetch result
```

A **narrative** is composed through `core.extraction_format.format_tool_result`,
the writer production uses, so the fixture cannot drift onto a shape production
never emits. A **listing** is substituted verbatim, because what a listing fetch
returns is already the whole string, wrapper included — there is nothing to
assemble.

Both reject an unresolvable reference at load: a probe pointing at a missing
file would otherwise run with an empty turn and report green. Both also
contribute the `content_id`s they carry, so a pinned
`expected_tool_arguments.content_id` naming an article the probe never scripted
is rejected — the failure where a drill-down answers confidently from a
different article and the answer reads correct.

Three tests hold the shapes: `tests/eval/test_turn_decisions_fetch_shape.py` (fetch
results and listing headers), `tests/eval/test_turn_decisions_session_shape.py` (a probe
opens the way a session opens), and `tests/eval/test_turn_decisions_narrative_ref.py` (a
referenced narrative composes through production's own renderer rather than a
hand-written string). Each carries a shrink-only allow-list of what predates it.

### Fixture file names

`<behaviour_area>.yaml` — snake_case, naming the class of behaviour rather than
any one assertion: `apply_routing`, `drill_down`, `save_rubric`,
`prompt_injection`. Same no-version-prefix rule.

### Sampling exceptions

None live. The one probe that carried a measured-rate `samples: 3` /
`pass_threshold: 2` setting (`apply_ask__opens_the_coaching_door`) was rewritten as
`coach__opens_on_explicit_request` on 2026-10-08 and runs once per case. The
cross-surface rule is in `STYLEGUIDE.md` §6.

## The ledger — which rule each probe guards

`ledger.yaml` maps every rule anchored in the active `main_agent` label to the probes
guarding it and the fixture file each lives in. A rule with `probes: {}` has no
probe — a line you can read rather than a number to compute. **60 rules, 30
guarded.**

```bash
uv run poe ledger    # regenerate after any fixture change
```

Committed and diffed by `tests/eval/test_probe_ledger.py`. Never hand-edited: a
diff means the corpus changed, and approving the diff is where that gets
noticed — the same pattern as `poe schema-check` against `docs/schema/*.dbml`.

**Why it exists.** On 2026-09-11 a probe was deleted by a bad text slice and the
full suite reported 1512 passed. Every check that existed asked a question about
the probes that were *present* — do their ids resolve, is their input shaped
like production, do they open like a session — and a deleted probe answers all
of them vacuously. Verified non-vacuous: deleting a probe fails this test while
the other 450 eval tests still pass.

**What it deliberately does not lock:** case counts, turn counts, `gate_state`,
which narrative a probe reads. A probe gaining a case is not a regression, and
locking it would churn the file on every legitimate edit until nobody read the
diff.

**Where the reasoning lives.** Not here. What a probe catches, why a case is
phrased oddly, which absence it turns on — all of that stays in the fixture's
`description`, next to the thing it describes. The ledger carries the file name
as a pointer; searching the probe name is the lookup. Two copies of one fact is
how this README's own counts went stale twice.

## Adding a probe

Drop an entry into one of the YAML files in `fixtures/` (or create a
new one). The loader picks it up automatically — no registry edit
needed. Pytest collects one test case per probe; one extra case per
`variations` entry.

## Iteration workflow — landing prompt / code changes with receipts

The eval substrate is reusable for **any** prompt iteration, not just the cycle that
produced it. Same shape applies to: a new `main_agent` label, an `ask_about_content`
sub-agent rewrite, a `session_summary` prompt edit, a tool-docstring tightening, a
Response Policy schema change. Walk-through:

1. **Name the failure** in one sentence. If you can't, you don't have a target — stop
   and observe production first (`session_replays`, datasette `frontdoor-health`). "v5
   over-clarifies on explicit save cues" is a target; "v5 feels off" is not.

2. **Write the smallest probe that reproduces it.** Drop a YAML entry in the right
   `fixtures/` directory:
   - Single-turn tool selection or response text →
     `merge_gates/turn_decisions/fixtures/`
   - Single-turn forensic re-run of a recorded production turn → `session_replays/`
     notebook
   - Offline prompt A/B with judge scoring → no category exists for this; it is done by
     hand in the workbench notebooks (`packages/eval/notebooks/ab_*.ipynb`). Building a
     package for it is a design decision, not a fixture drop

   Each surface has its own README with the YAML schema. The fixture is the test;
   nothing else needs editing.

3. **Baseline N-sample under the current state** before changing anything.

   ```bash
   PROBE_SAMPLES=3 MAIN_AGENT_PROMPT_LABELS=v6,v7 uv run pytest tests/agent/test_turn_decisions.py -v -m eval \
     -k "<your_probe_name>" --json-report --json-report-file=/tmp/baseline.json
   uv run python scripts/eval_matrix.py /tmp/baseline.json --baseline v6
   ```

   `PROBE_SAMPLES=3` here is an **iteration** tool, not a gate setting: you are
   comparing two prompt labels and want the comparison not to turn on one coin flip. Do
   not carry the threshold into the fixture afterwards — a committed
   `samples`/`pass_threshold` needs the input-ambiguity justification described in
   [`STYLEGUIDE.md`](../../../../STYLEGUIDE.md) ("When a probe may sample more than
   once"), and may never be added to turn a red probe green. If a probe only passes at
   2-of-3, that is the finding, not the workaround.

   Note the sweep is comparative, so it tolerates noise that a merge gate must not.
   Three runs is also too few to *measure* a rate: a probe that genuinely passes 80% of
   the time goes 3/3 green about half the time.

4. **Make the change, re-run the same sweep** with the new label or env var.
   `eval_matrix` prints per-(label, probe) pass / fail and highlights `REGRESSION`
   (baseline ✓ → candidate ✗) and `FIX` (baseline ✗ → candidate ✓) deltas, with summary
   `+N fixed, M regressed` per candidate. Read the deltas before reading anything else —
   they are the only output that matters.

5. **Decide based on receipts, not vibes.** If the cycle produces 2 fixes + 1 unrelated
   regression, the question is whether the regression is the same dimension. Don't ship
   a prompt that fixes a borderline UX issue but introduces a grounding failure (real
   example — v5 ::reach_mode regressed by quizzing from fabricated content while fixing
   the unrelated save-rubric bug).

6. **Land the receipt in the CHANGELOG.** Future-you needs to know what was measured to
   know what was decided.
   `feat(prompts/v5): Save-rubric fixes X (PROBE_SAMPLES=3: A/B fix-rate, C regression)`
   ages much better than `feat(prompts/v5): tune Save-rubric`.

### When to add a NEW probe

Add a new fixture entry when:
- You hit a production bug not covered by an existing probe (most common reason)
- You're considering removing a prompt rule and want to lock its behaviour first
- You're shipping a new tool / capability and want the trigger cue locked
- A probe flipped flaky under N=3 and you want a separate clean fixture for the stable
  case

Don't add a new fixture for: a single-session whim, a borderline phrasing you saw once,
a hypothetical "what if the user says X". The probe corpus should be a **debt journal of
real failures**, not a brainstorm of edge cases — every entry costs a sweep slot, and
over-broad probes flake. (There is no temperature knob to lean on: the primary backend
declares `reasoning_effort`, which puts it on the Responses API, where `temperature` is
rejected outright.)

### Cross-substrate composition

Several artefacts compose:
- `scripts/eval_matrix.py` reads any pytest-json-report from `turn_decisions` (and any
  future multi-label harness with `[prompt=<label>-<probe>]` parametrised IDs). No
  category-specific config.
- `PROBE_SAMPLES` / `PROBE_PASS_THRESHOLD` env vars work on the `turn_decisions` runner
  today.
- `MAIN_AGENT_PROMPT_LABELS` cycles the same probe set through multiple prompt labels in
  one sweep — the workhorse for comparing one prompt label against another. **This is
  decision-race usage borrowing the floor's corpus, not part of the floor.** The gate
  itself scores exactly one shipped label (`MAIN_AGENT_PROMPT_LABEL`); a multi-label
  sweep is an iteration tool whose output picks a candidate, and nothing merges or
  blocks on it. Keeping the distinction matters because a regression floor with
  candidate arms in it stops being able to say what "unchanged" means.

### Coverage caveat — what this substrate does NOT prove

The probe corpus is a **debt journal of known failures**, not a representative sample of
production behaviour. Every fixture exists because we hit a specific bug or wanted to
guard a specific rule:

- `save_rubric.yaml` — exists because of a save_brief / save_note ambiguity bug, and
  (folded in from the now-deleted `write_gate_safety.yaml`) because the agent auto-saved
  unprompted historically
- `voice_style.yaml` — was `v4_rule_regression.yaml`, written when rule cuts were under
  consideration for v5. Renamed 2026-09-11 once three of its four probes were dropped
  and the survivor's subject was plainly the behaviour area rather than a prompt version
- `drill_down.yaml` — exists because of a production drill-down → `ask_about_content`
  miss
- `prompt_injection.yaml` — exists because injection regression guard
- `session_resume.yaml` — guards the `resume_last_piece` tool description; the two
  probes that expect `recall` also guard `routing.reach_on_explicit_cue`

**No probe answers "what does the agent do on a randomly sampled user turn?"** This
means:

- A passing matrix sweep does NOT mean the agent is good — it means the specific failure
  modes we've named don't reproduce.
- A regression-free v5 ship doesn't preclude a wholly new failure mode appearing in
  production. (The reach_mode grounding-failure regression in v5 testing was caught
  *only* because we had a Reach-mode probe — it would have shipped silently otherwise.)
- Probes for "this turn shape works" are systematically underbuilt; probes for "this
  specific bug doesn't recur" are systematically overbuilt.

Ways to close that gap when it bites:
- Mine `sessions.db` for representative production turn samples → seed probes from real
  phrasings (currently done ad-hoc for `tool_selection.yaml` variations)
- Maintain a "smoke probe" set proving the agent stays functional across every major
  intent class (`fetch`, `summary`, `drill_down`, `save`, `recall`, `profile_update`,
  `mode_switch`) — not yet built
- Track unprobed failure modes from production sessions in `langfuse` + cross-reference
  against the probe corpus periodically

Today this is conscious shape, not a defect — single-builder project, the bugs that bite
get probes within hours. Worth surfacing so any future re-read knows what the receipts
cover and what they don't.
