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
| [`session_summary`](session_summary/README.md) | the session-summary prompt's compliance contract | yes | `uv run poe check` |

Three of the four skip themselves when `.env.eval` is absent. A skipped gate is
not a passing gate — see the non-vacuity rule in the style guide.
