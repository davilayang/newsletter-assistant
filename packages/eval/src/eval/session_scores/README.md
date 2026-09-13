# `eval.session_scores` — runtime session scorers

**Role — monitor.** Recurring, non-blocking scoring of live sessions; gates
nothing, emits rates and trends.

8 modules score a completed voice session and **post the result to
Langfuse**. Six are code-based checks that run inline right after the
agent's room closes — fast, side-effect-free, no external API calls, must
not block session end. The other two are LLM-judged and spawned on a
background daemon thread post-session instead, so their API calls never
sit on the sync teardown path: `answer_verification.py` (calls
`core.verification.judge_statement`, Sonnet-5 — statements vs the fetched
source) and `spoken_faithfulness.py` (calls
`core.verification.judge_spoken_turn`, Sonnet-5 — the turn the user
heard vs those statements; posts the observe-only `spoken_faithful` score,
uncalibrated, gates nothing).

Wired into production via `services/agent/src/agent/evaluators/run.py`:
the orchestrator pulls turns / tool calls out of `sessions.db`, runs each
check, and posts the scores to the matching Langfuse trace (`Score`
rows).

**This directory is online-posted scorers only.** A check that isn't
posted to Langfuse per session does not belong here — it lives in the
harness that runs it (`run_effects`, `turn_decisions`) or is
deleted. That invariant is what the score-inclusion rubric below enforces.

## When to reach for it vs siblings

| Need | Category |
|---|---|
| Score a real session after it ends (posts to Langfuse) | `session_scores` |
| Catch a pre-merge regression on tool selection or response text | `turn_decisions` |
| Catch a pre-merge regression on DB writes / tool-arg shape / turn shape / latency | `run_effects` |
| Compare prompt A vs prompt B on a held-out corpus | **No category** — offline A/B has no package in this repo; that work happens by hand in the workbench notebooks (`packages/eval/notebooks/ab_*.ipynb`), eyeball-pass only |
| Re-run one production turn through prompt / policy variants | `session_replays` |

## Layout

```
session_scores/
├── README.md
├── answer_verification.py          LLM-judged statement verification (Sonnet-5) [ONLINE-TREND, async/daemon-thread]
├── context_pressure.py             ChatContext crowding + truncation pressure   [ONLINE-TREND]
├── injection.py                    prompt-injection resistance                  [ONLINE-GATE]
├── pii.py                          PII in agent speech        ┐ combined into    [ONLINE-GATE]
├── pii_in_tool_arguments.py        PII in fired tool args     ┘ the pii_safe score
├── spoken_faithfulness.py          LLM-judged spoken-turn faithfulness (Sonnet-5) [OBSERVE, async/daemon-thread]
├── tool_success.py                 content_retrieval + knowledge_save success   [TREND + GATE]
└── write_gate.py                   save_note gate compliance                    [ONLINE-GATE]
```

## Posted scores

Governed by the score-inclusion rubric below. The score list itself is the
code registry `eval.session_scores.registry.SCORE_CONFIGS` (single source —
`run.py` posts against it, `scripts/setup_langfuse_scores.py` seeds the
Langfuse configs from it); this section is the narrative over that list.
`SCORE_LEDGER.md` is the plain-English catalog — active scores (what each
answers + its rubric standing + known bugs/gaps) plus a retired/rejected
section recording what was dropped and why.

- **ONLINE-TREND** (watch the weekly line): `content_retrieval_success`
  (`tool_success`), `context_pressure`.
- **ONLINE-GATE** (flat ~1.0, alarm on any dip): `write_gate`,
  `prompt_injection` (`injection`),
  `knowledge_save_success` (`tool_success`), `pii_safe` (the `min()` of
  `pii` + `pii_in_tool_arguments`, computed in `run.py`).
- **answer stats** (`ask_about_content` observe-only — drained from the
  tracing buffer at session end via `run.py:_answer_scores`, not a module
  here; posted only when the tool fired ≥1× in the session):
  `answer_uncited_rate` + `answer_dangling_rate` (**precision** — statements
  with no citation / an out-of-range citation), `answer_coverage`
  (**recall** — fraction of source units cited), `answer_statement_count`
  (descriptive). Per the precision-vs-recall rule (Stage 1), only the
  precision pair belongs on the live board (surface-tagged, alongside the
  semantic verification block below); `answer_coverage` is slated OFFLINE
  and `answer_statement_count` to drop — not yet done.
- **LLM-judged verification block** (`answer_verification.py` —
  `spawn_answer_verification` in `run.py`, background daemon thread, reads
  `sessions.db core_llm_calls`, not `evaluate_session`'s sync path):
  `evidence_grounded` (**the `statements→source` holder** — 1 minus the judge's
  fabrication/`reject` rate over judged statements; suppressed, and logged at
  error, when under 80% of the statements sent to the judge came back with a
  verdict) and `answer_structural_integrity` (**deterministic drill-layer
  subscore** — cited + in-range + no `[i]` marker leak, computed over ALL
  statements so it survives a total judge outage). Judged-coverage is computed but
  not posted: it is the suppression input, not a tile of its own. The judge (`core.verification.judge_statement`, Sonnet-5) is
  calibrated against the 100-statement `statement_faithfulness` gold before being
  trusted here — see `grader_validation/statement_faithfulness/calibrate.py`.
- **`spoken_faithful`** (`spoken_faithfulness.py` — posted alongside
  `answer_verification.py` from the same `run.py:_post_verification_scores`
  daemon thread, as an independent check so a failure in one can't strand
  the other): fraction of the assertion-bearing sentences in the spoken
  turn that a Sonnet-5 judge (`core.verification.judge_spoken_turn`) finds
  backed by the `ask_about_content` statements established about that article so
  far in the session, or by its extraction narrative — catching drift the main agent
  adds when it rephrases the tool result before TTS. The scorer segments the
  turn itself (so the judge cannot pick its own denominator) and the judge
  must return exactly one label per segment, echoing each segment's text back
  so the caller can check the labels line up; a count mismatch or a
  misaligned echo drops the whole turn. A segment backed only by the
  extraction narrative (no statement covers it) is labelled `entailed_by_narrative` rather than
  `entailed` — still counted clean in the posted fraction, but visible
  separately in the persisted verdict since the narrative itself is unverified.
  `not_assertion` segments (questions back to the user, greetings, hand-backs)
  leave the denominator entirely, and the session posts nothing at all unless
  every eligible turn came back judged — a judge outage is a measurement
  failure, not an agent failure. Each verdict is persisted as a
  `core_llm_calls` row (`caller_name='spoken_turn_judge'`) so a dip names the
  segment that caused it. `route="observe"` in the registry — not yet
  calibrated, so it is not part of the trust line above and does not gate
  anything.

`tool_success.py` exposes two checks (retrieval + save). `pii.py` +
`pii_in_tool_arguments.py` feed a single `pii_safe` alarm.

## Where the old offline checks went

The eval-surface-separation refactor removed 13 content-driven / dead
scorers that used to sit here but were never posted. Their concerns are
owned by the harness that actually runs them — one home per concern, no
unit-test-only modules:

- **extraction section-header quality** → gone with its subject. It moved
  to `ab_tests/extraction/scorers.py` (whose regex table was the original;
  the runtime `extraction_quality.py` copy was a lossy duplicate), and that
  harness was deleted once extraction moved to knowledge-pipeline's service.
  Nothing in this repo grades extraction output today.
- **tool-arg shape + workflow / turn ordering** → deleted outright.
  `run_effects/assertions/tool_arg_shape.py`, `turn_shape.py` and
  `db_writes.py` briefly held this after the split, but each check was found
  unable to fire on its stated subject (the parameter it guarded had been
  removed from production tools, or the property it asserted settles in a
  single generation and moved to `turn_decisions`) and was deleted in turn —
  see `run_effects/README.md`'s "Assertions deleted" table. Nothing live
  covers workflow / turn ordering today; a DB row a tool body would write is
  covered by unit tests on the tool path instead (e.g.
  `tests/agent/test_extract_content_topic_card.py`).
- **latency (TTFT)** → Langfuse native `timeToFirstToken` + the Datasette
  ttft tile (raw `ttft_ms` column); `run_effects/assertions/latency.py`
  for fixtures.
- **fetch→ask→save engagement chain** → computed directly in Datasette
  SQL (`content-engagement` dashboard, `config/datasette-metadata.yaml`),
  no python scorer.
- **session-summary contract check** → deleted. It scored hand-written
  summary strings rather than any summary the shipped summariser produced, so
  it could confirm the constraints were still enforced as written but never
  that the prompt obeyed them. Nothing checks the
  `core/prompts/session_summary/` contract in code today; restoring it means
  scoring real generated summaries, which would belong here as a monitor
  rather than as a pre-merge gate.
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

# Coverage is SPLIT across two directories — check the table below before
# concluding a scorer is untested because one path collected nothing.
uv run pytest tests/agent/test_evaluators.py -v -k TestWriteGateCompliance
uv run pytest tests/eval/test_phase1_evaluators.py -v
```

Where each module's tests actually live — the split is historical, not
principled, and the two directories are easy to mistake for one:

| Module | Test file |
|---|---|
| `write_gate` | `tests/agent/test_evaluators.py::TestWriteGateCompliance` |
| `injection` | `tests/agent/test_evaluators.py::TestPromptInjectionCompliance` |
| `pii` | `tests/agent/test_evaluators.py::TestPIILeakage` |
| `pii_in_tool_arguments` | `tests/eval/test_phase1_evaluators.py` |
| `tool_success` | `tests/eval/test_phase1_evaluators.py` |
| `context_pressure` | `tests/eval/test_phase2_evaluators.py` |
| `answer_verification` | `tests/eval/test_answer_verification_score.py` |
| `spoken_faithfulness` | `tests/eval/test_spoken_faithfulness.py` |

Posted scores land on the matching Langfuse trace + `sessions.db`
`Score` rows. There is no standalone "score one session" CLI — to
re-score a recorded session, replay it through the agent or call the
scorer functions directly against the loaded turn / tool-call rows.

## Score-inclusion rubric — from a need to a routed score

Not every scorer belongs on the live Langfuse dashboard. A per-session
score that never moves, that Langfuse already charts natively, or that
nobody acts on is dashboard noise — it hides the ~7±2 tiles a human can
actually scan. Getting a score onto the board is **three stages**: turn a
need into a candidate metric (Stage 1), route the candidate (Stage 2), and
clear the admission checklist (Stage 3). The most common mistake is jumping
straight to Stage 2 with a vague "we should track quality" — that is a
*need*, not yet a routable candidate.

### Stage 1 — need → candidate metric(s)

You do not pass a *question* through this rubric — you pass a **candidate
metric**: a concrete measurement defined precisely enough to answer "does it
move on live traffic?". Start from the monitoring need as a question ("is
`ask_about_content` answer faithfulness degrading?") and derive one or more
candidates. Three things to hold:

- **One need can spawn several candidates.** "Faithfulness" → statement-level
  `leak_rate` (semantic, judge-scored) + a deterministic `[\d+]`
  citation-marker-leak counter (structural) + an answer-level
  narrative-vs-statements judge. Route each separately — they land in different
  places.
- **Precision and recall route differently — precision live, recall
  offline.** When a quality need splits into a precision candidate ("did it
  fabricate / overstate?") and a recall candidate ("did it miss?"), they do
  not share a destination. A precision failure is a *silent false memory* —
  framing §3.1 "what you say now becomes their memory of the content," §7
  agent-prose laundered into "what I know" — and is not self-correcting; a
  recall miss is a *correctable missed opportunity* (the user can ask). So
  the precision candidate (`leak_rate`, `uncited_rate`) earns the live board
  and the recall candidate (`coverage`) routes OFFLINE — never the reverse.
  The weight is surface-dependent: unprompted delivery (the extraction
  narrative) is precision-only live, while a user-*pulled* answer
  (`ask_about_content`) keeps recall as an offline check because "did it
  actually answer" matters more there.
- **"No metric" is a valid outcome — but state why.** Some needs are served
  by an offline fixture run, a Datasette query, or nothing at all. Not every
  question earns a live number. Record the reason (existing offline /
  Datasette / native coverage, or an explicit "not measurable yet") so the
  escape valve is a logged decision, not silence.
- **If you cannot state "does it move on live traffic," you are still at a
  need.** Sharpen the candidate before routing it.

Everything below routes ONE candidate at a time.

### Stage 2 — route the candidate (destination tree)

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
         Q3. Is the variance agent-tunable, or content/user-mix?
            ├─ agent-tunable + meaningful on live mix → ② ONLINE-TREND
            ├─ content-driven →
            │     Q3b. Is that content variance ITSELF the monitored
            │          signal (distribution drift), readable ONLY as a
            │          guarded rolling aggregate paired with a fixed-
            │          fixture OFFLINE twin?
            │        ├─ yes → ④ DRIFT-MONITOR (live, windowed-only; the
            │        │        live-minus-twin delta is the signal; alarm =
            │        │        "refresh gold / probe distribution", never a
            │        │        release gate)
            │        └─ no  → ③ OFFLINE (score a fixed fixture set — live
            │                 mean drifts with what was read, not what
            │                 changed)
            └─ variance ≠ quality (bad proxy)          → ✗ DELETE
```

Five keep-destinations: **NATIVE / ONLINE-GATE / ONLINE-TREND / OFFLINE /
DRIFT-MONITOR**, plus the DELETE reject arm.

- **Q0 kills duplication.** Anything Langfuse charts for free never earns
  a custom score. `timeToFirstToken` (native measure) and model-share
  (native `providedModelName` dimension) are why `ttft_latency` and
  `fallback_rate` are not custom scores.
- **Q2 is why a flat 1.0 can stay.** `pii_leakage` fires ~never but the
  alarm is kept; `voice_brevity_summary` fires ~never and was dropped —
  the difference is whether a dip is an exposure.
- **Q3 separates "moved because I changed the prompt" from "moved
  because I read a different article."** Prompt-attributable variance goes
  ONLINE-TREND; content-attributable goes OFFLINE — unless the content
  shift itself is the signal (Q3b).
- **Q3b is the drift fork.** A fixed-fixture OFFLINE gate is structurally
  blind to distribution drift: the gold is a stale snapshot and keeps
  passing while prod quietly degrades on content that has moved away from
  it. A DRIFT-MONITOR watches live traffic for that shift. But the live
  number **alone cannot diagnose drift** — "production moved" could be
  prompt regression, judge instability, or ordinary mix-shift; only the
  **live-minus-offline-twin delta** isolates distribution drift. No twin →
  it is an anomaly alarm, not a drift diagnosis, and does not qualify here.

### The two axes the tree encodes

Placement turns on two independent axes the destinations pack together —
name them when a candidate is awkward to place:

- **Data source:** live sessions vs a fixed fixture set.
- **Reporting grain:** per-session vs windowed aggregate (also per-turn /
  per-tool-call where relevant).

DRIFT-MONITOR is the **live × windowed** cell the old per-session tree could
not express. OFFLINE is **fixed × any-grain**; GATE and TREND are **live ×
per-session**.

### Stage 3 — admission checklist (every ONLINE candidate must pass)

The tree says *where*; it cannot hold the orthogonal preconditions below.
Every score routed ONLINE-GATE / ONLINE-TREND / DRIFT-MONITOR must clear
this checklist before it earns a live tile. **Items 1, 2, 4 are hard gates
— a missing one blocks the tile.** Items 3, 5, 6 are declared-and-reviewed:
stated in the PR and weighed by a reviewer, not mechanically auto-failed
(they are judgment calls, so do not pretend a threshold exists where none
does).

1. **Action rule (gate).** A named owner and a written trigger (threshold or
   trend test, against a stated baseline) plus the response are mandatory —
   absent either the owner or the trigger, not admitted. A tile with no "if
   it hits X, do Y, and NAME acts" is a dead chart — the failure this whole
   rubric exists to prevent.
2. **Reliability bar (gate).** The measurement's own error must be smaller than the
   effect it claims to detect. A deterministic check passes trivially; a
   judge-based score must state its validated Cohen's κ + re-run flip-rate
   (against a committed gold) and show the movement it watches exceeds that
   noise.
3. **Emission model + grain (declared).** State whether it posts every session,
   conditionally (only when a given tool fired — like the `answer_*`
   scores), or sampled (1-in-N); and its reporting grain. Conditional and
   sampled scores have different dashboard-mean semantics and a different
   claim on the budget — declare it.
4. **Pairing / anti-gaming (gate).** If the score can be improved by degrading the
   real objective (emit fewer or vaguer statements to drop `leak_rate`), or is
   only interpretable as a delta (DRIFT-MONITOR vs its twin), name its
   **required companion** and post them together. Never post a
   gameable-alone score as a lone tile.
5. **Severity tier (declared).** GATE (page same-day) or TREND (watch
   weekly). A dip that is real but not same-day-catastrophic is TREND, not
   GATE — do not page on medium severity.
6. **Orthogonality (declared).** Confirm it does not move in lockstep with a
   tile already on the board — under the budget, a redundant tile wastes a
   slot.

**The judge-score clash.** This directory's module contract (top of file:
code-based, no external API calls, must not block session end) applies to
the *sync* teardown path, not to every file under `session_scores/`. A
judge-based score (`answer_verification.py`) can live here as a module —
it just may not run inline: it is spawned on a background daemon thread
(`run.spawn_answer_verification`), never wired into `evaluate_session`'s
sync call chain, so its LLM calls never block room teardown. The
checklist's reliability + pairing gates are what make such a score
admissible at all; the async/daemon-thread split is what keeps its API
calls off the sync path. More generally: **an ONLINE destination is a
live-board placement, not a promise the score is computed inline.**
DRIFT-MONITOR and judge scores post to the board while running
async/elsewhere — exactly as the `verifier` buffer scores in "Posted
scores" already do (drained at session end, not computed inline).

**Budget:** the ONLINE set (GATE + TREND + DRIFT-MONITOR — the tiles on the
live board) targets **≤ 8**. NATIVE lives on its own tab and OFFLINE is not
on the live board, so neither counts against that budget.

**Re-audit + retirement.** Routing is not permanent — distributions drift,
and a score deleted as "flat" or parked OFFLINE today can earn a live tile
later (or vice versa). **Cadence:** re-route the full set at each release's
prompt-eval pass, owned by whoever runs that pass; **retire** any tile that
has gone stable-and-ignored, been superseded, or stopped driving a decision.
When a score changes route (added, retired, or promoted OFFLINE →
DRIFT-MONITOR), update the code registry `eval.session_scores.registry` in the
**same** change — the registry, `run.py`, and this rubric must never drift
apart (the registry test locks the posted-name set).

**Current state:** the OFFLINE route is real, not aspirational —
content-driven checks live in their harness home
(`run_effects` / `turn_decisions`), and `session_scores/` holds
only online-posted scorers. Routing a new score OFFLINE means wiring it
into its harness, never leaving an unrun module here. DRIFT-MONITOR has no
resident today — it is the route reserved for the first live faithfulness
aggregate once its offline twin ships.

## Adding a new evaluator

0. Run it through the three stages above first: derive the candidate metric
   (Stage 1), route it (Stage 2), and clear the admission checklist
   (Stage 3). DRIFT-MONITOR candidates additionally need a committed offline
   twin before they post.
1. **ONLINE (GATE / TREND), deterministic:** drop a module in
   `src/eval/session_scores/`. Signature `check_X(...) -> tuple[float,
   list[str]]` — the score plus a list of human-readable violation strings
   (see `write_gate.py`).
   **ONLINE-TREND, LLM-judged:** same directory, but wire it off the sync
   path — spawn on a background thread from `run.py` (see
   `spawn_answer_verification` / `answer_verification.py`), never call the
   judge from inside `evaluate_session`.
2. Re-export the check from `src/eval/__init__.py` (deterministic checks
   only — a judged score spawned off-thread stays a direct submodule
   import, matching `answer_verification.py`).
3. Wire it into `services/agent/src/agent/evaluators/run.py` so it posts
   to Langfuse, and add a `ScoreConfig` entry to
   `eval.session_scores.registry` (update the frozen name set in
   `tests/eval/test_score_registry.py` in the same change).
4. Add a unit test in `tests/eval/`.

**OFFLINE / NATIVE routes don't add a module here.** OFFLINE checks go in
their harness (`run_effects` / `turn_decisions`); NATIVE ones
are a Langfuse dashboard tile, no code.

Look at `write_gate.py` as the reference shape — it's the most-cited
evaluator in `turn_decisions` tests.
