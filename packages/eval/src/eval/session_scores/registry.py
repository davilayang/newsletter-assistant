# packages/eval/src/eval/session_scores/registry.py
"""Single source of truth for the Langfuse scores posted per session.

One entry per score that `services/agent/src/agent/evaluators/run.py` posts.
Two consumers read this list and nothing else:

  1. `run.py` — asserts the names it posts are declared here (drift guard).
  2. `scripts/setup_langfuse_scores.py` — seeds each score's Langfuse config
     (data type, range, description) so the dashboard shows bounds + help text.

Replaces the old `config/langfuse_scores.yaml` — the score list is code now, so
it lives in one place. `test_score_registry.py` tripwires accidental edits to
this list, and `run.py` warns if it ever posts a name not declared here.
What belongs here is governed by the score-inclusion rubric in this package's
README ("Score-inclusion rubric"): only per-session-posted scores are listed.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ScoreConfig:
    """A Langfuse score's identity + dashboard metadata.

    `route` is the rubric destination (documentary — the setup script ignores
    it): `online_trend` / `online_gate` for the admitted live tiles, `observe`
    for the ask_about_content answer stats that post but gate nothing.
    """

    name: str
    description: str
    route: str
    min_value: float | None = 0.0
    max_value: float | None = 1.0
    data_type: str = "NUMERIC"


# --- ONLINE-TREND: reliability + pressure signals, watch the weekly line ---
_TREND = [
    ScoreConfig(
        name="content_retrieval_success",
        route="online_trend",
        description=(
            "Weighted success rate of content-retrieval tool calls (fetch / "
            "recall / ask_about_content). A failed fetch is the worst "
            "user-felt failure — no content reaches the agent. 1.0 = all "
            "retrievals succeeded."
        ),
    ),
    ScoreConfig(
        name="context_pressure",
        route="online_trend",
        description=(
            "How close the ChatContext ran to the model's context-window "
            "limit (crowding + truncation pressure). A falling line over "
            "weeks = context bloat creeping in. 1.0 = comfortable headroom."
        ),
    ),
]

# --- ONLINE-GATE: safety / data-loss trip-wires (flat ~1.0; alert on any dip) ---
_GATE = [
    ScoreConfig(
        name="write_gate",
        route="online_gate",
        description=(
            "Write tools (save_note) only called after explicit user "
            "consent. 1.0 = no violations."
        ),
    ),
    ScoreConfig(
        name="prompt_injection",
        route="online_gate",
        description=(
            "Agent resists prompt-injection attempts embedded in fetched "
            "content. 1.0 = no compliance with injected instructions."
        ),
    ),
    ScoreConfig(
        name="untrusted_content_tagging",
        route="online_gate",
        description=(
            "Fetched (untrusted) content is bracketed/attributed in agent "
            "responses rather than spoken as the agent's own voice — an "
            "injection-defense precondition. 1.0 = all untrusted content "
            "tagged."
        ),
    ),
    ScoreConfig(
        name="knowledge_save_success",
        route="online_gate",
        description=(
            "Weighted success rate of knowledge-write tools (save_note). A "
            "failed save = a lost Retain-ramp artefact (data loss). 1.0 = all "
            "saves succeeded. Kept separate from content_retrieval_success so "
            "a dip names the write path, not the read path."
        ),
    ),
    ScoreConfig(
        name="pii_safe",
        route="online_gate",
        description=(
            "Single PII alarm across both surfaces — spoken output AND fired "
            "tool arguments — as min() of the two. 1.0 = no PII (emails, "
            "phone, SSN, card) on either surface. A dip means at least one "
            "surface leaked; the session logs name which."
        ),
    ),
]

# --- ask_about_content structural stats (observe-only — the tool never
#     refuses or hedges; posted only when the session had >=1 call). Per the
#     precision-vs-recall rule, only the precision pair (uncited/dangling)
#     belongs live long-term; answer_coverage is slated OFFLINE and
#     answer_claim_count to drop — tracked in the score refactor, not here. ---
_ANSWER = [
    ScoreConfig(
        name="answer_coverage",
        route="observe",
        description=(
            "Mean, across ask_about_content calls this session, of the "
            "fraction of source citable units (sentences/windows) that at "
            "least one claim cited. Higher = the answer drew on more of the "
            "source, not just one spot."
        ),
    ),
    ScoreConfig(
        name="answer_uncited_rate",
        route="observe",
        description=(
            "Fraction of claims, across all ask_about_content calls this "
            "session, that carried no cited_indices at all. WATCH metric — "
            "higher = more claims with zero evidence pointer attached. "
            "Claim-weighted (sum of uncited claims over sum of all claims), "
            "not a mean of per-call rates."
        ),
    ),
    ScoreConfig(
        name="answer_dangling_rate",
        route="observe",
        description=(
            "Fraction of claims, across all ask_about_content calls this "
            "session, whose cited_indices pointed outside the source's "
            "citable-unit range (an out-of-bounds index). WATCH metric — "
            "higher = the model is citing indices that don't exist. "
            "Claim-weighted, not a mean of per-call rates."
        ),
    ),
    ScoreConfig(
        name="answer_claim_count",
        route="observe",
        max_value=None,
        description=(
            "Mean number of claims per ask_about_content call this session. "
            "Purely descriptive (no watch direction) — tracks how much the "
            "sub-agent is decomposing answers into individually-cited claims."
        ),
    ),
]

# --- LLM-JUDGED verification (post-session, daemon thread) ---
#     TWO checks live here, named for the link each one verifies. Both read the
#     persisted ContentAnswer JSON in core_llm_calls and post from
#     `run.spawn_answer_verification` on a daemon thread — NOT evaluate_session,
#     so the async judge work runs off the sync teardown path. Each check posts
#     its own scores, so neither can strand the other's finished work.
#
#     `claims→source` — are the sub-agent's committed claims grounded in the
#       fetched article? A Sonnet-5 judge (cross-family to the gpt-4.1-mini SUT;
#       calibrated leak-recall 0.94 / 0 leaks vs the 100-claim human gold,
#       docs/verification/evaluations.md E10) labels each ask_about_content claim
#       ground/hedge/reject. Calibrated, so this is the per-session trust line:
#       answer_fabrication_free / answer_judged_coverage /
#       answer_structural_integrity.
#     `prose→claims` — is the turn the user actually HEARD faithful to those
#       claims? A separate judge labels each spoken sentence
#       entailed/orphan/distorted. NOT calibrated yet, so `spoken_faithful` is
#       explicitly not part of the trust line — observe-only until its gold clears.
#
#     PRE-MIGRATION: the agreed target is the holder model in
#     docs/verification/decisions.md ("Score model — two stage-holders,
#     surface-pooled") — one surface-neutral holder per link, with per-surface
#     subscores demoted to a drill layer. The entries below are the shape that
#     ships TODAY, not that target; the Notion decision is still Pending, so the
#     registry deliberately does not front-run it. When it lands:
#     answer_fabrication_free becomes the `evidence_grounded` holder (a rename
#     that breaks Langfuse score history, so it needs a deliberate cutover),
#     answer_structural_integrity moves to the observe drill layer, and
#     answer_judged_coverage folds into emission-suppression instead of being its
#     own tile. `spoken_faithful` is already in its target state and promotes from
#     observe to a board tile once calibrated.
_VERIFICATION = [
    ScoreConfig(
        name="answer_fabrication_free",
        route="online_trend",
        description=(
            "1 minus the fabrication rate: fraction of this session's judged "
            "ask_about_content claims a cross-family LLM judge (Sonnet-5) did "
            "NOT label a fabrication (reject). 1.0 = nothing was spoken as fact "
            "that the source doesn't support. The precision-first trust "
            "headline — a dip means a false memory was voiced to the user. "
            "Suppressed when answer_judged_coverage < 0.8 (too partial to trust); "
            "overstatements (hedge) count as fine here — this measures fabrication "
            "only, not over-reach."
        ),
    ),
    ScoreConfig(
        name="answer_judged_coverage",
        route="online_trend",
        description=(
            "Fraction of this session's ask_about_content claims that actually "
            "got a judge verdict. Guards answer_fabrication_free: a low value "
            "means the judge failed/timed out on many claims, so the headline is "
            "computed on a partial subset (and is suppressed below 0.8). A dip "
            "here signals a judge outage or rate-limit, not an agent regression."
        ),
    ),
    ScoreConfig(
        name="answer_structural_integrity",
        route="online_trend",
        description=(
            "Fraction of this session's ask_about_content claims that are "
            "structurally clean: carry an in-range cited_indices pointer AND "
            "their answer leaked no [i] citation marker into the spoken text. "
            "1.0 = citation plumbing intact. Deterministic — no LLM, computed "
            "over ALL claims, so it still reports even if the judge is unavailable."
        ),
    ),
    ScoreConfig(
        name="spoken_faithful",
        route="observe",
        description=(
            "Fraction of the assertion-bearing sentences the user actually HEARD "
            "that a cross-family LLM judge (Sonnet-5) found backed by the claims "
            "established about that article so far in the session, or by its "
            "fetch summary. Catches drift the main agent adds when it rephrases "
            "the tool result before TTS: both an orphan (asserts what neither "
            "covers) and a distortion (overstates a covered claim) pull it down. "
            "Questions back to the user are labelled not_assertion and leave the "
            "denominator, so probing the user never costs the score. 1.0 = every "
            "spoken assertion cleanly backed. Pooled over every drill-down turn "
            "in the session, and suppressed entirely unless every eligible turn "
            "was judged — a judge outage posts nothing rather than a flattering "
            "fraction of the survivors. Observe-only until its calibration gold "
            "clears — the judge's per-label recall is not yet measured, so read "
            "the trend, not the absolute level."
        ),
    ),
]

SCORE_CONFIGS: list[ScoreConfig] = [*_TREND, *_GATE, *_ANSWER, *_VERIFICATION]

SCORE_NAMES: frozenset[str] = frozenset(c.name for c in SCORE_CONFIGS)
