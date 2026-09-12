# `eval.merge_gates` — the pre-merge regression floors

**Role — regression-floor.** Each subdirectory scores **one shipped subject
against a committed baseline**. No candidate arms, no registry: a race between
competing configs belongs in `ab_tests/`, and scoring that reports without
blocking belongs in `session_scores/`.

A change that turns one of these red is merge-blocking. Everything here exists
to stop a regression reaching production, so a red result is a decision to
make, never a number to note.

Conventions — roles, gate states, the subject-seam rule, the standing
invariants, quarantine lifecycle, non-vacuity, and the five questions to ask
before adding a case — live once in
[`../../../STYLEGUIDE.md`](../../../STYLEGUIDE.md), not here.

## The gates

Subdirectories are organised by **harness** — how the gate runs — rather than
by which feature it guards. Harness is what CI has to reason about: whether an
API key is needed, whether it runs offline, whether it touches a database, what
it costs. Feature grouping still matters and lives *inside* each gate, as the
grouped-behaviour view in its README, where it stays stable while individual
fixtures churn.

Read as a set, the three answer different questions about the agent:
**what it decided in a turn**, **what a run left behind**, and **how good an
answer was**. Nothing executes in the first — no tool body runs, nothing is
written — which is the real line between it and the second; both drive
multi-turn conversations, and only the second dispatches tools and persists
rows. The third is different in kind: it scores a *population* of gold items
against a committed baseline with a calibrated jury, rather than asserting
per-case expectations.

**Grouping and naming answer different questions, and they do not conflict.**
What belongs in one directory is decided by harness — cases that boot the same
machinery, need the same credentials and cost the same to run travel together.
What the directory is *called* is decided by the unit it observes, following
`<scope>_<what is checked>`. Naming a directory after its harness would be
uninformative here precisely because the harness is the grouping key: every
gate under `merge_gates/` probes an LLM, so "probe" distinguishes nothing
between siblings.

Two directories were renamed under that rule, so older commits and changelog
entries use the previous names:

| was | is now | why it moved |
|---|---|---|
| `llm_probe/` | `turn_decisions/` | named the instrument, not the unit observed — every gate here probes an LLM. |
| `agent_session/` | `run_effects/` | collided with production's own `AgentSession` (instantiated in `services/agent/src/agent/agent.py`, and a span name in `tracing.py`), with the sibling `session_replays` category, and with its own `mode: replay`. |
| `answer_faithfulness/` | unchanged | already `<scope>_<property>`, and "faithfulness" names the scored property more precisely than a bucket word like "quality" would. |

| Gate | Subject | Offline? | Run |
|---|---|---|---|
| [`turn_decisions`](turn_decisions/README.md) | the active `main_agent` prompt label | no — needs `.env.eval` | `uv run poe test-turn-decisions` |
| [`run_effects`](run_effects/README.md) | assertions spanning several of the agent's own generations — call counts, did-it-continue, did-it-stop. Anything a single generation settles belongs in `turn_decisions`. Rename to `step_sequences` pending (issue #536) | replay yes; `mode: llm` needs `.env.eval` | `uv run poe test-run-effects` |
| [`answer_faithfulness`](answer_faithfulness/README.md) | the shipped `ask_about_content` answer shape | no — needs `.env.eval` | `uv run poe test-answer-faithfulness` |

Run by its own `poe` task (which sets `EVAL_GATE_REQUIRED=1`), a gate missing
`.env.eval` credentials raises instead of skipping — a skipped gate is not a
passing gate, per the style guide's non-vacuity rule. A broader run that merely
collects the same modules still skips them (`run_effects` skips only its
`mode: llm` fixtures either way).

**A former fourth gate, `session_summary`, was removed rather than kept.** It
scored a compliance function over hand-written summary strings — no model call,
no fixtures, no baseline — so it had no harness to be grouped by, and its
subject was the checker rather than any summary the shipped summariser
produced. A prompt edit that started emitting banned openers would have kept it
green. Restoring it as a gate means scoring real generated summaries; a version
that scores live `sessions.summary` rows belongs in `session_scores/` as a
monitor, not here. Worth revisiting when the session summary carries more
weight in the wider system than it does today.
