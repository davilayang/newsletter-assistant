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

| Gate | Subject | Offline? | Run |
|---|---|---|---|
| [`llm_probe`](llm_probe/README.md) | the active `main_agent` prompt label | no — needs `.env.eval` | `uv run poe test-llm-probe` |
| [`agent_session`](agent_session/README.md) | the full agent: tool dispatch, DB writes, session lifecycle | replay yes; `mode: llm` needs `.env.eval` | `uv run poe test-agent-session` |
| [`answer_faithfulness`](answer_faithfulness/README.md) | the shipped `ask_about_content` answer shape | no — needs `.env.eval` | `uv run poe test-answer-faithfulness` |

All three skip themselves when `.env.eval` is absent (`agent_session` only for
its `mode: llm` fixtures). A skipped gate is not a passing gate — see the
non-vacuity rule in the style guide.

**A former fourth gate, `session_summary`, was removed rather than kept.** It
scored a compliance function over hand-written summary strings — no model call,
no fixtures, no baseline — so it had no harness to be grouped by, and its
subject was the checker rather than any summary the shipped summariser
produced. A prompt edit that started emitting banned openers would have kept it
green. Restoring it as a gate means scoring real generated summaries; a version
that scores live `sessions.summary` rows belongs in `session_scores/` as a
monitor, not here. Worth revisiting when the session summary carries more
weight in the wider system than it does today.
