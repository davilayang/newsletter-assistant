import re

from dataclasses import dataclass
from typing import Literal

from core.prompts import get_prompt
from pydantic import BaseModel, Field

_MAX_UNIT_CHARS = 500  # a unit longer than this won't localise a citation usefully


def _window(text: str, size: int = 320) -> list[str]:
    out: list[str] = []
    cur = ""
    for w in text.split():
        if cur and len(cur) + len(w) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def build_citable_units(content_md: str) -> list[str]:
    # ponytail: naive sentence split (breaks on "Dr."/decimals — harmless for
    # citation resolution). Real prod finding (2026-07-11): caption-sourced
    # transcripts can have ~4 periods in 72KB, so sentence-split alone yields
    # giant units — any over-long unit is re-chunked into fixed word windows so
    # a citation still points at a localisable span. Ceiling: window boundaries
    # are arbitrary; upgrade to a real tokenizer only if the POC shows it costs recall.
    units: list[str] = []
    for s in re.split(r"(?<=[.!?])\s+", content_md):
        s = s.strip()
        if not s:
            continue
        units.extend(_window(s) if len(s) > _MAX_UNIT_CHARS else [s])
    return units


class Claim(BaseModel):
    text: str
    cited_indices: list[int] = Field(default_factory=list)


class GroundedAnswer(BaseModel):
    rendered_answer: str = ""  # natural-prose reply — what the tool speaks
    claims: list[Claim] = Field(
        default_factory=list
    )  # evidence pointers — verified only


@dataclass(frozen=True)
class GroundingResult:
    grounded_claims: list[Claim]
    ungrounded_claims: list[Claim]


# Hard tokens (numbers + quoted spans): exact substring. Entity words
# (capitalized): matched per-word (codex review) so paraphrase survives.
# ponytail: the `(?<![A-Za-z.])` guard drops a digit-run glued to a letter or a
# preceding decimal point, so a version/identifier ("v0.1", "IPv6", "GPT-4") yields
# NO hard token instead of a false-rejecting partial ("v0.1" → stray "1"). Ceiling:
# such identifiers aren't positively anchored (they pass Layer 1 vacuously, like any
# tokenless claim) and formats like "GPT-4"/"$1.2B"/"10-20" stay un-anchored — a
# tracked Layer-1 gap, not chased here since false-reject (not false-pass) is the risk.
_HARD_RE = re.compile(r'"[^"]+"|(?<![A-Za-z.])\b\d[\d,.]*\b')
_ENTITY_RE = re.compile(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*")

# ponytail: _CAP_STOP is a STOPGAP, not a principled fix (codex 2026-07-12) — a
# single-word-capitalization + denylist heuristic rots when phrasing/casing shifts
# across content types. Ceiling/upgrade path: if false-reject creeps back (watch via
# Task 6 scores), narrow the entity check to only unambiguously-extractable anchors —
# numbers, quoted spans, and MULTI-word proper-noun runs — and drop single-word
# capitalization inference entirely. Kept as-is for Phase 0.5 because the POC showed
# it drives false-reject to ~0 on real content and the lexical check is opportunistic
# (not load-bearing), so the cheap heuristic is proportionate. Don't over-invest here.
#
# Capitalized function words that are NOT entities — they appear capitalized only
# because a claim is a sentence and they start it (or a clause). POC 2026-07-12:
# WITHOUT this filter, sentence-initial capitals ("They", "Search", "Two",
# "Connections", "State"…) counted as entities and false-rejected 43% (9/21) of
# true conceptual claims — every one an R3 false-reject (L2 confirmed entailed).
# Filtering these + the claim's own first word collapsed false-reject to ~0 (1/20)
# with zero loss of true catch (adversarial still 5/5 refused, 0 false-pass).
_CAP_STOP = frozenset(
    {
        "The",
        "They",
        "It",
        "This",
        "That",
        "These",
        "Those",
        "Two",
        "Each",
        "An",
        "A",
        "In",
        "Their",
        "There",
        "He",
        "She",
        "We",
        "You",
        "Search",
        "Connections",
        "State",
        "Both",
        "Some",
        "All",
        "One",
        "First",
        "Second",
        "Third",
        "Its",
        "His",
        "Her",
        "Our",
        "When",
        "While",
        "If",
        "As",
        "For",
    }
)


def _hard_tokens(text: str) -> list[str]:
    return [t.strip('"').strip() for t in _HARD_RE.findall(text)]


def unchecked_claims(claims: list[Claim]) -> list[Claim]:
    # Grounded claims Layer 1 could not actually check: no hard token (number/quote)
    # AND no entity word. verify_grounding's `all()` over empty token lists returns
    # True, so these pass vacuously. The auto-pass bucket the shadow-dump audits.
    return [c for c in claims if not _hard_tokens(c.text) and not _entity_words(c.text)]


def verify_call_stats(res: "GroundingResult") -> dict:
    # One per-call telemetry record — buffered live, session-aggregated at end.
    # outcome reuses classify_outcome so the score matches what render_verified_reply
    # actually spoke.
    return {
        "outcome": classify_outcome(res),
        "grounded": len(res.grounded_claims),
        "ungrounded": len(res.ungrounded_claims),
        "unchecked": len(unchecked_claims(res.grounded_claims)),
    }


def _hard_present(cited: str, tok: str) -> bool:
    # Boundary-aware, NOT plain substring (codex 2026-07-12): a claimed "4" must
    # not match inside source "64", nor "0.45". Left guard blocks a preceding word
    # char / digit-dot-comma. Right guard blocks a trailing digit and a decimal or
    # thousands separator ("90.5", "90,000") but ALLOWS a trailing sentence period /
    # list comma so a number ending a clause ("day 90.") still grounds.
    return (
        re.search(rf"(?<![\w.,]){re.escape(tok)}(?![\w])(?![.,]\d)", cited) is not None
    )


def _word_present(cited: str, word: str) -> bool:
    # Word-boundary match (codex 2026-07-12): entity "Ada" must not match inside
    # "Adaptive". Both sides on \b. Tolerant of simple singular/plural drift
    # (2026-07-13): a claim's fluent "SDKs" must match source "SDK" — same entity,
    # over-refusal-only (an adversarial claim has no entity to fold, so no false-pass).
    stem = word[:-1] if word.endswith("s") and len(word) > 1 else word
    return re.search(rf"\b{re.escape(stem)}s?\b", cited) is not None


def _entity_words(text: str) -> list[str]:
    words = text.split()
    initial = words[0] if words else ""
    out: list[str] = []
    for run in _ENTITY_RE.findall(text):
        for w in run.split():  # per-word, not the whole run
            if w in _CAP_STOP or w == initial:
                continue  # sentence-initial / function-word capital, not an entity
            out.append(w)
    return out


def verify_grounding(answer: GroundedAnswer, units: list[str]) -> GroundingResult:
    grounded: list[Claim] = []
    ungrounded: list[Claim] = []
    for claim in answer.claims:
        if not claim.cited_indices:
            ungrounded.append(claim)  # uncited claim — nothing to ground against
            continue
        if any(i < 0 or i >= len(units) for i in claim.cited_indices):
            ungrounded.append(claim)  # dangling pointer
            continue
        # Strip markdown emphasis before matching: Medium/markdown source wraps
        # identifiers and versions in italic/bold ("_LLMSchemaCompareOperator_",
        # "0.4.0_"), and a word-char "_" glued to a token defeats the \b entity
        # boundary and the number right-guard — a real prod false-reject (whole
        # cited answer refused). Comparison-only; the sub-agent still sees clean units.
        cited = re.sub(
            r"[_*]", " ", " ".join(units[i] for i in claim.cited_indices)
        ).lower()
        hard_ok = all(_hard_present(cited, t.lower()) for t in _hard_tokens(claim.text))
        ent_ok = all(_word_present(cited, w.lower()) for w in _entity_words(claim.text))
        if hard_ok and ent_ok:
            grounded.append(claim)  # incl. tokenless claims (Layer 2 deferred)
        else:
            ungrounded.append(claim)
    return GroundingResult(grounded, ungrounded)


def _gap_hedge(ungrounded: list[Claim]) -> str:
    # Gap-named hedge (framing §9 Q5: name the specific gap, not a blank "part of
    # that"). Names WHAT KIND of thing couldn't be backed — a figure / a name —
    # NOT the unconfirmed value: echoing "64 GPUs, unconfirmed" would still plant
    # the wrong number in the listener's ear, defeating a verifier meant to keep
    # bad specifics out of memory. Kind derived from the failed claim's token class.
    kinds: set[str] = set()
    for c in ungrounded:
        if _hard_tokens(c.text):
            kinds.add("figures")
        if _entity_words(c.text):
            kinds.add("names")
    what = " or ".join(sorted(kinds)) or "details"
    return (
        f"I looked, but I couldn't confirm the {what} in that against the source — "
        "I don't want to give you something I can't back."
    )


_NO_GROUNDING = "I don't see anything in the source that directly answers that."


def classify_outcome(result: GroundingResult) -> Literal["grounded", "hedge", "refuse"]:
    # Single source of truth for the three render outcomes — reused by
    # render_verified_reply (production) and the verifier benchmark eval, so the
    # eval scores exactly what ships.
    if not result.grounded_claims and not result.ungrounded_claims:
        return "refuse"
    if result.ungrounded_claims:
        return "hedge"
    return "grounded"


def compose_ask_instruction(question: str) -> str:
    # The base ask_about_content instruction (answer-from-source, shaped by
    # question type), loaded from the versioned `ask_about_content` prompt family
    # so it's A/B-selectable like every other prompt. Shared by production
    # content.py (both plain and verify paths) and the verifier eval, so the eval
    # measures the prompt production ships. The dynamic Question tail stays in code.
    body = get_prompt("ask_about_content", "current")
    return f"{body}\n\nQuestion: {question}"


def compose_grounded_instruction(base_instruction: str) -> str:
    # The verify-mode tail appended to the base ask_about_content instruction —
    # shared with the eval so it can't drift from the prompt production ships.
    # Wording tuned by A/B against the live verifier (2026-07-13, N=6 on real content):
    # generous citation + verbatim names/numbers + FEW claims cut over-refusal (17%→12%)
    # because verify_grounding unions a claim's cited units — a wider union and copied
    # wording give the lexical check more surface to match, and few claims mean one
    # citation miss doesn't hedge the whole reply. The "don't cite lines that don't
    # answer" guard keeps the unanswerable path empty (refusal-miss stayed 0%).
    return (
        base_instruction + "\n\nThe prior message's source lines are numbered `[i]`. "
        "Put your natural spoken reply in `rendered_answer`. In `claims`, list the "
        "factual claims it makes — keep this list SHORT (one claim per main point, not "
        "one per sentence). For each claim, cite every `[i]` line that supports any part "
        "of it, not just one; when in doubt, include the line. For names and numbers, "
        "copy the source's exact wording into the claim text. If the answer is not in "
        "the source, leave claims empty — do not cite lines that don't actually answer "
        "the question."
    )


def render_verified_reply(answer: GroundedAnswer, result: GroundingResult) -> str:
    # Three outcomes:
    #  - zero claims → the sub-agent grounded NOTHING (its own "not in source"
    #    signal, or an uncited assertion — Case 8b). Refuse uniformly on the
    #    source's boundary; never trust an uncited rendered_answer.
    #  - some ungrounded → gap-named hedge (names the KIND of unconfirmed thing).
    #  - all grounded → speak the natural prose unchanged.
    # ponytail: still whole-answer coarse — partial-strip (speak only the grounded
    # portion) deferred until the POC shows it's worth the prose surgery.
    outcome = classify_outcome(result)
    if outcome == "refuse":
        return _NO_GROUNDING
    if outcome == "hedge":
        return _gap_hedge(result.ungrounded_claims)
    return answer.rendered_answer
