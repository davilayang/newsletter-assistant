import re

from dataclasses import dataclass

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
_HARD_RE = re.compile(r'"[^"]+"|\b\d[\d,.]*\b')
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
        if any(i < 0 or i >= len(units) for i in claim.cited_indices):
            ungrounded.append(claim)  # dangling pointer
            continue
        cited = " ".join(units[i] for i in claim.cited_indices).lower()
        hard_ok = all(t.lower() in cited for t in _hard_tokens(claim.text))
        ent_ok = all(w.lower() in cited for w in _entity_words(claim.text))
        if hard_ok and ent_ok:
            grounded.append(claim)  # incl. tokenless claims (Layer 2 deferred)
        else:
            ungrounded.append(claim)
    return GroundingResult(grounded, ungrounded)
