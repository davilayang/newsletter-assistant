# Prompt architecture — layered prompts for the voice agent

The voice agent doesn't run on a single system prompt. It runs on a
**layered** prompt stack — main prompt + tool docstrings + per-turn
injections — and that layering is what keeps the surfaces from fighting
each other. This document describes the rubric for what belongs where,
the discipline for evolving each layer, and the worked examples that
shaped the convention.

## The layers

| Layer | Where it lives | What it carries |
|---|---|---|
| **Main prompt** | `packages/core/src/core/prompts/main_agent/<label>.md`, loaded by `services/agent/src/agent/agent.py` at module import | Persona / voice / hard constraints / cross-tool arbitration |
| **Tool docstrings** | The `"""…"""` block under each `@function_tool()` in `services/agent/src/agent/tools/` | Single-tool contract: what / when / how-args / what-not-here |
| **Per-turn injections** | System messages added at turn time by `agent.py` (Topic Card / Profile Card / Response Policy) | Opaque to main prompt; treated as silent context for *this* turn |
| **Lens** | Currently behind `MEMORY_LENS_ENABLED` (default true, flipped false for the deprecation experiment) | Deprecating — was a per-turn directive that mandated phrasing shape |

The loader strips the design-notes header (everything above the first
`\n---\n`) before the prompt reaches the LLM. See
`packages/core/src/core/prompts/README.md` for the file convention.

## The rubric — what belongs where

| Content type | Layer |
|---|---|
| Persona / voice / hard constraints | Main prompt |
| Cross-tool arbitration (which of N tools to call for case X) | Main prompt |
| Cross-cutting policy (be conservative with paid LLM calls, always cite source) | Main prompt |
| Single-tool when-to-use | Tool docstring |
| Single-tool how-to-use / argument shapes | Tool docstring |
| User-visible behavioural contracts (anti-fabrication, naming gaps) | Main prompt — *may* name a tool when the tool is load-bearing for the contract |
| Turn-specific shaping (this turn's angle, anchor, next move) | Per-turn injection |
| Stable identity / profile facts | Per-turn injection (Profile Card) |
| Prepared content memory for the current fetched item | Per-turn injection (Topic Card) |

Two heuristics keep the rubric usable in edge cases:

1. **If the content is about a single tool and a single tool only, it
   belongs in that tool's docstring.** Otherwise it's cross-cutting.
2. **If removing the rule would change how the agent *speaks* (not just
   what it calls), it belongs in the main prompt.** Voice rules can't
   live in docstrings — the LLM doesn't read docstrings to decide tone.

## Intentional duplication is OK

When a cross-tool rule has single-tool relevance, **state it primarily
in main, echo briefly in the relevant docstrings.** This is not a
violation of the rubric — the layers read at different times and the
echo prevents the docstring being read in isolation from drifting.

Worked example: URL provenance. The main prompt says "an item URL must
come from a `fetch_subscription` listing before `fetch_subscription_item`
can use it; arbitrary URLs go to `fetch_user_content`." The
`fetch_subscription_item` and `fetch_user_content` docstrings each echo
the rule in one sentence so a future maintainer touching either tool
sees the constraint without needing to grep the main prompt.

**Smell test:** if a single-tool docstring is doing the main prompt's
job (cross-cutting behavioural guidance — "be conservative", "always
cite", "ask before drilling"), promote it to main. The docstring should
only carry rules whose scope is one tool.

## The Bug #4 worked example

The drill-down bug (Phase 1, fixed in PR #309) is what crystallised the
discipline.

**Before:** the main prompt said *"use `ask_about_content` for gaps,
contradictions, tradeoffs the summary doesn't cover."* The
`ask_about_content` docstring (post-Phase-1 first attempt) said *"Do
NOT call this tool repeatedly for the same question."* When the user
pushed past the summary level, the LLM read both layers, found the
"don't repeat" warning more emphatic than the "use it" invitation, and
paraphrased from context instead of drilling.

**After:** the docstring owns the when-to-use *and* the scoped don't-
repeat ("refine the question if the previous answer was insufficient,
don't re-ask verbatim"). The main prompt is silent on operational
specifics for `ask_about_content`. The per-turn policy directive names
the tool when intent + content_id imply unambiguous choice ("Next move:
drill_down via ask_about_content(content_id=X)").

**Lesson:** removing layer contradiction is structural; scenario tests
are what actually prevent regression. Wording changes between layers
don't have unit tests; code review can't catch a behavioural shift in
an LLM-driven system.

## Bug #5 — the same lesson in the other direction

Bug #5 (the v0.26.17 docstring fix that didn't stick) was Bug #4's
mirror image: a *docstring* fix that was structurally outranked by the
*main prompt*. The main prompt had three lines actively discouraging
`ask_about_content` ("discuss only what's in the summary"; "use only
when the user asks for absences"; "only call `ask_about_content` for
things genuinely missing"). Production data: 8/8 drill_down policy
turns missed `ask_about_content` invocations across three recent
sessions.

System prompt > tool docstring for LLM tool-selection (well-established
in Anthropic / OpenAI tool-use writeups). Whichever layer is more
emphatic, more recent, or more specific wins. A docstring fix
contradicting the main prompt is invisible to the LLM under the main
prompt's authority.

The v2.md rewrite (PR #311) removed the three discouraging lines and
reframed the rule positively ("when the user pushes past the summary
level — specific quotes, mechanisms, named examples, gaps, tradeoffs
— use `ask_about_content`"). The structural fix needed to happen in the
layer that was already winning the contradiction.

## Prompt-family versioning convention

All prompt families live under
`packages/core/src/core/prompts/<family>/<label>.md` with a single
shared loader `core.prompts.get_prompt(family, label)`. Three families
today:

- `main_agent/` — the LiveKit voice agent's system prompt
  (`MAIN_AGENT_PROMPT_LABEL`)
- `extraction/` — the sub-agent prompt that compresses fetched content
  into structured sections + a Topic Card JSON block
  (`EXTRACTION_PROMPT_LABEL`, default `v4`)
- `session_summary/` — the post-session summariser prompt
  (`SESSION_SUMMARY_PROMPT_LABEL`)

Per-version metadata header (rationale + ship date + diff intent) lives
at the top of each `<label>.md`, above the `\n---\n` separator. The
active label per family is tracked at both session-level
(`sessions.main_agent_prompt_label`) and per-LLM-call
(`llm_events.prompt_label`), so ablation has clean attribution.

**Adding a new version:** drop `<label>_v2.md` (or whatever the next
label is) alongside the existing files, header notes the rationale +
date + diff intent, flip the `Settings.*_prompt_label` default after
canary. Old versions stay on disk indefinitely — they are the
rollback target and a future ablation candidate.

**Adding a new family:** create `<family>/v1.md`, add the
`<FAMILY>_PROMPT_LABEL` field on `Settings`, register the family →
field mapping in `core/prompts/__init__.py`. Shared loader handles
label resolution + file read + per-call logging in one place.

## Eval-driven discipline

**Tool docstrings are prompts.** Wording changes don't have unit tests
and code review can't catch behavioural shifts in LLM-driven systems.
Every tool docstring change, policy injection change, or main-prompt
rewording must ship with a behavioural scenario in
`packages/eval/scenarios/`.

The scenario YAML demonstrates the buggy behaviour pre-fix AND asserts
the fixed behaviour post-fix. When the assertion needs more than a
binary tool-call check, add an LLM-judge rubric to the scenario. When
the pattern is worth catching in production, add a post-session
evaluator under `packages/eval/src/eval/post_session/`.

**Two validation layers:**

1. **Layer 1 — tool-routing parity** via a side-by-side harness: each
   scenario runs through both labels with the same model + temperature
   + turn history; only the system prompt differs. Binary tool-call
   assertion. Cheap, fast, low noise. The deepeval scenario suite at
   `packages/eval/scenarios/` is the production-grade version of this.
2. **Layer 2 — text-quality drift** via LLM-as-Judge. Sampled
   production turns through both labels; judge scores persona
   adherence, verbosity match, policy compliance, specificity on a
   1–5 rubric per-axis (not aggregated). Catches what Layer 1 misses
   — banned-vocabulary drift, document-shape voice, paraphrase-check
   adoption.

Layer 1 must pass before the label flip. Layer 2 is the gate for
flipping the default; the binary suite passing doesn't license a
silent persona shift.

## Rationale comments in prompts

When a prompt line is non-obvious (a hard constraint that exists
because of a prior bug, or a duplication that serves two functions),
add an inline HTML comment explaining *why* it's shaped that way:

```markdown
Use `fetch_subscription_item` for web URLs, `fetch_user_content` for anything else.
<!-- Reason: URL provenance rules out guess-and-check patterns that broke
     attribution in production. See Bug #22 / PR #271. -->
```

These comments stay across versions so future audits understand the
constraint origin. Cite the bug / issue / PR number for traceability.
Apply to new constraints going forward; not retroactively required for
existing lines.

The loader strips the design-notes header but does NOT strip inline
HTML comments below the `---` separator — they reach the LLM. That's
acceptable for short rationale notes (few tokens, low signal) but
budget-watch if you add many.

## Observability at the layer level

Every LLM call records which prompt version was active. Captured
per-call in `llm_events.prompt_label` and per-session in
`sessions.main_agent_prompt_label`. When diagnosing a behavioural
regression, query by label to isolate prompt-driven vs. tool-driven
vs. policy-driven causes.

Datasette / Langfuse dashboards can filter on
`sessions.main_agent_prompt_label` so the impact of a v1→v2 swap is
visible per-metric. The `policy_log` table does not carry the label
directly — slice it by joining `policy_log.session_id` against
`sessions.main_agent_prompt_label` when you need per-prompt policy
attribution.

## Pattern name — "instrumented feature flagging with quality gates"

The Phase 1 → Phase 2 sequence (Option B docstring fix → production
evidence → Fallback A escalation; v1 → v2 prompt → compare.py
post-fix re-run → Layer-2 drift check → flip) is a worked example of
**shipping the architecturally-cleaner version with monitoring +
pre-defined fallback paths, rather than pre-emptively shipping the
safer-but-leakier version.**

Use the pattern for future risky LLM-app changes where production
evidence is cheaper to gather than design-time certainty:

1. Ship the cleaner version under a feature flag / label
2. Define the quality gates upfront (Layer 1 binary, Layer 2 drift)
3. Predefine the fallback path (Option A escalation, or the rename in
   Fallback B)
4. Watch production for N sessions
5. Flip the default OR escalate to the fallback based on the gates
