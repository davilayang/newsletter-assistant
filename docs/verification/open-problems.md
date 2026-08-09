# Verification — open problems (bug → idea bridge)

The **ideation lane**. Reads the shipped foundation (`approaches.md`,
`evaluations.md`) and current status (`README.md`, `decisions.md`), pulls the
verification-relevant bugs, and turns each into a candidate direction to try.
This is where new solutions get seeded — distinct from `decisions.md` (what's
settled) and `maturity-axes.md` (the forward map of directions the program can
travel).

## How this table is maintained

The Notion **Knowledge OS — Bugs** database is the source of truth. This file is
a curated projection of the *verification-relevant* subset — regenerate it after
a bug lands or resolves, same surface-then-confirm discipline `decisions.md` uses
for the Decisions DB. Not every bug appears here; only the ones bearing on
whether the agent's spoken output is grounded.

## Open problems (from the Bugs DB)

Verification-relevant open bugs (status Triaged / In Progress) as of 2026-08-06.
Projection of the "Knowledge OS — Bugs" DB; regenerate on change.

### Spoken-grounding faithfulness (the core of this subsystem)

| Bug (severity) | Surface / axis it hits | Candidate direction |
|---|---|---|
| **Agent confabulates denial of source coverage** — says "the content doesn't mention X" without checking, then `ask_about_content` confirms it *does* (High) | Free main-agent turn (axis 1, unverified surface); a fabrication the shipped verifier structurally can't see because it fires *outside* `ask_about_content` (axis 3a). Root: agent treats the injected Topic Card's *highlights* as the *full* source, so absence-from-card reads as absence-from-source. | The sharpest argument for extending scope past the one tool: a known fabrication on an unverified surface. Near-term prompt guard — "never assert the source omits X without calling `ask_about_content`; the Topic Card is highlights, not coverage." Longer-term: a negative-claim ("source doesn't cover…") detector, and this is fresh evidence for the axis-1 summary/free-turn move. |
| **Agent forces a cross-domain Profile tie-back when no real bridge exists** (Low) | Free-turn faithfulness + reference-type axis 4 (claim-provenance — laundering a non-existent bridge as a real one). Root: extraction always populates `transferable_pattern`, model treats a populated field as licence to bridge. | Provenance-class check (is the tie-back grounded or invented?); upstream, let extraction leave `transferable_pattern` blank when the domain doesn't transfer. |

### Reliability preconditions for the verified surface (framing §9.1)

*Not grounding bugs themselves, but silent failures on the one surface verification covers — they must be named before deeper work builds on it.*

| Bug (severity) | Surface / axis it hits | Candidate direction |
|---|---|---|
| **`ask_about_content` returns "content not found" when the upstream fetch failed all tiers** — silent drill-down dead-end (High) | The verified tool itself; failure F01. `fetch_and_cache` logs all-tier-failure but writes no discoverable state the tool can check. | Write a `content_state ∈ (full / snippet_only / unavailable)` signal to the store; the tool returns a structured "unavailable" the LLM can act on, not an empty lookup. |
| **Agent doesn't recover from "not found"** — no retry, no escalation, no user surface (High) | Remediation (axis 3b) on the verified surface; risks confabulation to fill the gap. | Extend the grounding rule so a "not found" return triggers a plain user-facing gap statement + a recovery offer, instead of being treated as opaque. |
| **`tool_calls.is_error` always 0** — fail-soft returns (empty string, "not found") record as success (Med) | Judge-trust / telemetry integrity (axis 5). Fail-soft outcomes are invisible, so any verification signal built on tool success is blind to them. | Per-tool result-validation predicate (empty / "not found" → `is_error=1`) checked post-call by the dispatcher. |

### Grounding degradation under load

| Bug (severity) | Surface / axis it hits | Candidate direction |
|---|---|---|
| **100-turn session saturates `context_pressure=1.00`** — agent repeats already-said material with cosmetic rephrasing, no fresh substrate to ground in (Med) | Grounding quality decays over a long session; amplified by the "not found" cascade above and the absence of intra-session compaction. | Fix the content-unavailability cause first; add turn-history compaction when pressure crosses a threshold. |

## Standing problems not yet in the Bugs DB

Known holes already recorded in the story-bank docs — candidate ideation seeds
that predate a Bugs-DB row. (Axis numbers reference `maturity-axes.md`.)

| Problem | Where recorded | Axis it hits |
|---|---|---|
| **Claims aren't forced to cover `rendered_answer`** — spoken prose can assert what no claim covers, so it escapes claim-level checking. | `approaches.md` (failure F09, "uncaught by construction") | 3a detection reach · 6 unit-of-judgment |
| **Evidence-union prompt smears support across units** — a per-unit verdict silently degrades to per-claim; blocks any span-level verify. | `approaches.md` (Approach 1 accepted holes) | 6 unit-of-judgment |
| **Cross-claim composition** — individually-grounded claims can still compose into a false whole (D-FActScore, 2402.05629). | `approaches.md` (Approach 1 accepted holes) | 3a detection reach |
| **KP extraction quality gates any shared-substrate move.** Two findings: (a) E7 — KP's atomic claim store over-refuses when used as a verification *target* because its extraction dropped a supporting claim; (b) KP's own extraction-fidelity baseline runs ~93% claim-level grounding, with the residual failures being fact-slot hallucinations (training-data priors leaking into specific-fact fields). KP already names an un-built mitigation — require a source citation on each specific-fact field so a fabricated citation fails validation, i.e. the grounded-by-construction move. If built, cite an **index into pre-numbered source units** (the drill-down's proven, forge-proof handle) rather than KP's proposed raw offset / quote, which can drift or be paraphrase-fabricated. | `evaluations.md` E7 + KP extraction-fidelity baseline | 4 reference type |
