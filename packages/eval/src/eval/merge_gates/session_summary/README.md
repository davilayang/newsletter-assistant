# session_summary

Offline eval for the post-session summariser prompt family
(`packages/core/src/core/prompts/session_summary/`, consumed at module import
by `services/agent/src/agent/memory/summarize.py`). That prompt writes the
5-8 sentence recap stored on `sessions.summary` — the text a returning user
sees as "what did we talk about last time."

## Role — regression-floor, not a monitor

This is **not** a production monitor and posts nothing to Langfuse. It is the
**sole unit-test-run compliance check** of the session-summary prompt
contract: a plain pytest module (`tests/eval/test_session_summary.py`) that
runs on every `uv run poe check` / `uv run poe test` pass, using hand-written
summary strings, not live LLM calls. If the prompt's five constraints (listed
in the docstring of `session_summary_compliance.py`) ever regress silently —
say a prompt edit reintroduces a banned opener or drifts the word-count
target — this is the only thing in the repo that would catch it.

## Subject seam

`check_session_summary_compliance(summary, turn_count)` in
`session_summary_compliance.py`. Pure function, no I/O, no model call — it
takes a summary string (as produced by the live prompt, or a hand-written
fixture standing in for one) plus the session's turn count, and returns
`(score, violations)`.

**Blind spot, stated plainly.** The subject under test is the *checker*, run
over hand-written strings — not the shipped prompt and not any summary the
prompt produced. So this gate proves the constraints are still enforced as
written; it cannot prove the live summariser satisfies them. A prompt edit that
starts producing banned openers keeps this green, because no prompt output ever
reaches the check. Closing that needs a fixture of real generated summaries
scored by the same function; until then, treat a green result as "the contract
is intact", not "the summariser complies".

## Axes

Five binary checks against a fixed summary string, `score = checks_passed / 5`:

1. **No banned openers** — `"The user"`, `"The conversation"`, `"During"`,
   `"This session"` (these read as third-person meta-commentary about the
   session rather than a recap of its content).
2. **No temporal self-references** — `"today"`, `"this session"`,
   `"just now"`, `"earlier"`, `"a moment ago"` (the summary is read back in a
   later session, so present-tense-relative language is stale by
   construction).
3. **No markdown** — headers, bold/italic markers, bullet lists (the summary
   is read aloud by the voice agent; markdown syntax would be spoken as
   literal characters).
4. **Word count** — 80-150 words for normal sessions; sessions with fewer
   than 6 turns (trivial) are capped at 2 sentences instead, since a long
   recap of a two-turn exchange is padding, not signal.
5. **No routine-action mentions** — `"saved a note"`, `"indexed"` (these are
   implementation-detail confirmations, not part of what was actually
   discussed).

Missing or empty summaries score `1.0` with no violations — there is nothing
to evaluate, and an absent summary is a different failure mode (a missing
write), not a prompt-compliance one.

## Gate

**Merge-blocking**, per the project's prompt-change merge gate (any PR
touching `packages/core/src/core/prompts/session_summary/*` must run the
suite below — it runs automatically as part of `uv run poe check` / `uv run
poe test`, there is no separate `poe` alias for it — and must not merge on a
regression the change caused). All five checks are deterministic
regex/word-count assertions; there is no floating threshold and no baseline
file to keep in sync.

## Does NOT cover

- **Content correctness** — whether the summary accurately reflects what was
  actually discussed in the session. This only checks *shape* (no banned
  openers, no markdown, right length), not whether the recap is faithful to
  the transcript. A fluent, well-formed, completely wrong summary scores
  `1.0`.
- **Live-model behaviour** — no calls to the summariser LLM; fixtures are
  hand-written strings standing in for prompt output, not real generations.
- **The recap's usefulness for the returning-user experience** — that is a
  product/UX judgment made by reading actual summaries in `sessions.db`, not
  something a checks-passed ratio can answer.

## Run

```bash
uv run pytest tests/eval/test_session_summary.py -v
```

Also runs automatically as part of `uv run poe check` and `uv run poe test`
— a plain pytest module, not a `.env.eval` harness, so no API key is needed.

## Data

No fixture files or gold corpus — every case is a hand-written summary string
literal, inline in `tests/eval/test_session_summary.py`, one per constraint
under test. No API key or `.env.eval` required.
