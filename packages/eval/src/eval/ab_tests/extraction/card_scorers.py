"""Mechanical Topic Card quality scorers — no LLM calls.

Empirical anchor (PR #320 replay sweep on session newsletter-94b0b07bf9ec):
manually-enriched card unlocked 6/6 downstream sub-topics where v4 production
and v5-auto cards both only surfaced 4/6. These deterministic scorers exist so
extraction-prompt A/B can be judged on per-card quality without paying for
3 noisy 21-turn replay runs per candidate.

Four orthogonal axes:

- length_compliance:    % populated fields ≤ 25 words (anchor-useable)
- distinctness:         1 - mean pairwise Jaccard overlap across the five
                        content fields (each field opens a different sub-topic)
- specificity:          % populated fields containing ≥ 1 proper-noun token
                        (named handle the listener can reach for)
- tieback_concreteness: % candidate_tie_backs that are attributed concretes
                        (named paper/person/org), not bare concept labels

The combined score ranks MANUAL_ENRICHED > V4_PROD ≈ V5_AUTO on the empirical
fixtures in tests/eval/test_card_scorers.py — if a future change inverts that
ranking, the heuristics are no longer faithful to what we observed.
"""

import json
import re
import statistics

from dataclasses import dataclass
from itertools import combinations

from knowledge.topic_vocab import TopicCard

MAX_WORDS_PER_FIELD = 25

_CONTENT_FIELDS: tuple[str, ...] = (
    "core_mechanism",
    "best_example",
    "second_example",
    "main_tension",
    "transferable_pattern",
)

# Small hand-rolled stopword list. Big enough to filter noise, small enough to
# stay zero-dep. If two fields share only stopwords + structural words after
# this filter, they are genuinely about different things.
_STOPWORDS: frozenset[str] = frozenset(
    """
    a an the and or but if while of in on at to for from with by as is are was
    were be been being have has had do does did will would should could may
    might can this that these those it its they them their there here we us
    our you your i me my he she his her not no so than then too very can't
    don't isn't aren't wasn't weren't won't wouldn't shouldn't couldn't into
    onto over under about after before between during through above below up
    down out off again further once also more most some any all each every
    other another such same own only just both either neither nor whether
    however therefore because since although though unless until when where
    why how what which who whom whose
    """.split()
)

# A "weak concept label" — single bare acronym or a short generic AI/ML phrase
# with no attribution. Tie-backs matching this pattern fail concreteness.
_WEAK_TIEBACK_KEYWORDS: tuple[str, ...] = (
    "rlhf",
    "rag",
    "chain-of-thought",
    "chain of thought",
    "agentic ai",
    "data-centric ai",
    "data centric ai",
    "scaling laws",  # bare; "Kaplan scaling laws" passes via proper-noun rule
    "llm scaling",
    "transfer learning",
    "fine-tuning",
    "prompt engineering",
)

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'\-]*")


def _word_count(text: str) -> int:
    return len(_WORD_RE.findall(text))


def _content_words(text: str) -> set[str]:
    """Lowercased content words with stopwords removed."""
    return {w.lower() for w in _WORD_RE.findall(text) if w.lower() not in _STOPWORDS}


def _has_proper_noun(text: str) -> bool:
    """Capitalized token not at sentence start counts as a proper noun.

    Iterates through sentences; the first word of each is skipped because its
    capitalization is sentence-initial, not a name.
    """
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        tokens = _WORD_RE.findall(sentence)
        for tok in tokens[1:]:
            if tok[0].isupper() and tok.lower() not in _STOPWORDS:
                return True
    return False


def _populated_fields(card: TopicCard) -> dict[str, str]:
    """Return populated string content-fields (skips title + tiebacks)."""
    out: dict[str, str] = {}
    for name in _CONTENT_FIELDS:
        val = getattr(card, name, None)
        if val:
            out[name] = val
    return out


# ────────────────────────────────────────────────────────────────────────────
# Scorers
# ────────────────────────────────────────────────────────────────────────────


def card_length_compliance_score(card: TopicCard) -> tuple[float, list[str]]:
    """Fraction of populated string fields whose word count is ≤ MAX_WORDS_PER_FIELD.

    `candidate_tie_backs` items are checked individually. Empty/None fields
    are not counted.
    """
    violations: list[str] = []
    total = 0
    passing = 0

    for name in (*_CONTENT_FIELDS, "title"):
        val = getattr(card, name, None)
        if not val:
            continue
        total += 1
        wc = _word_count(val)
        if wc <= MAX_WORDS_PER_FIELD:
            passing += 1
        else:
            violations.append(f"{name} has {wc} words (max {MAX_WORDS_PER_FIELD})")

    if card.candidate_tie_backs:
        for i, item in enumerate(card.candidate_tie_backs):
            if not item:
                continue
            total += 1
            wc = _word_count(item)
            if wc <= MAX_WORDS_PER_FIELD:
                passing += 1
            else:
                violations.append(
                    f"candidate_tie_backs[{i}] has {wc} words "
                    f"(max {MAX_WORDS_PER_FIELD})"
                )

    if total == 0:
        return 1.0, []
    return passing / total, violations


def card_distinctness_score(card: TopicCard) -> tuple[float, list[str]]:
    """1 - mean pairwise Jaccard overlap across the 5 content fields.

    Score is in [0, 1]; 1.0 means every populated content field uses a
    disjoint content-word vocabulary (different sub-topics), 0.0 means every
    field repeats the same words.

    Returns (score, list of (field_a, field_b, jaccard) for pairs with
    overlap > 0.4 — the threshold above which two fields read as the same
    sub-topic in practice).
    """
    populated = _populated_fields(card)
    if len(populated) < 2:
        return 1.0, []

    word_sets = {name: _content_words(text) for name, text in populated.items()}

    overlaps: list[float] = []
    high_overlap: list[str] = []

    for (a, sa), (b, sb) in combinations(word_sets.items(), 2):
        union = sa | sb
        if not union:
            jaccard = 0.0
        else:
            jaccard = len(sa & sb) / len(union)
        overlaps.append(jaccard)
        if jaccard > 0.4:
            high_overlap.append(f"{a} ~ {b} (overlap {jaccard:.2f})")

    mean_overlap = sum(overlaps) / len(overlaps)
    return 1.0 - mean_overlap, high_overlap


def card_specificity_score(card: TopicCard) -> tuple[float, list[str]]:
    """Fraction of populated content fields containing at least one proper-noun token."""
    populated = _populated_fields(card)
    if not populated:
        return 1.0, []

    vague: list[str] = []
    specific = 0
    for name, text in populated.items():
        if _has_proper_noun(text):
            specific += 1
        else:
            vague.append(f"{name} has no proper-noun anchor")

    return specific / len(populated), vague


def card_tieback_concreteness_score(card: TopicCard) -> tuple[float, list[str]]:
    """Fraction of candidate_tie_backs that are attributed concretes.

    An attributed concrete contains a proper-noun token AND is not a bare weak
    concept label. Empty/None tie-backs score vacuously perfect (no claim
    being made — different from making a weak claim).
    """
    items = card.candidate_tie_backs or []
    items = [t for t in items if t]
    if not items:
        return 1.0, []

    weak: list[str] = []
    strong = 0
    for item in items:
        lowered = item.lower()
        is_weak_label = lowered in _WEAK_TIEBACK_KEYWORDS or any(
            lowered.strip() == kw for kw in _WEAK_TIEBACK_KEYWORDS
        )
        if not is_weak_label and _has_proper_noun(item):
            strong += 1
        else:
            weak.append(f"weak tie-back: {item!r}")
    return strong / len(items), weak


# ────────────────────────────────────────────────────────────────────────────
# Hook-length scorer — per-attribute word count vs ≤8-word "hook" threshold
# ────────────────────────────────────────────────────────────────────────────

DEFAULT_HOOK_ATTRIBUTES: tuple[str, ...] = (
    "core_mechanism",
    "transferable_pattern",
    "main_tension",
    "best_example",
    "candidate_tie_backs",
)

DEFAULT_HOOK_WORD_THRESHOLD = 8
"""Design target for the response-policy "Anchor on:" hook. Calibration sweep
on dev split (N=6, v4 vs v5, 2026-05-31) showed string-attribute medians of
14-22 words — both prompts fail this threshold ~100% of the time. The 0% pass
rate is the finding, not a reason to relax the threshold: v6 needs to shrink
these hooks. If a future iteration argues for relaxing, cite a fresh sweep."""

_BULLET_PREFIX_RE = re.compile(r"^\s*[-*•]\s+")


@dataclass(frozen=True)
class HookLengthResult:
    attribute: str
    word_count: int
    passes_threshold: bool
    threshold: int


def _hook_word_count(text: str) -> int:
    return len((_BULLET_PREFIX_RE.sub("", text or "")).split())


_TOPIC_CARD_BLOCK_RE = re.compile(
    r"```(?:json)?\s*(\{.*?\})\s*```",
    re.DOTALL,
)


def extract_topic_card_dict(extraction_text: str) -> dict | None:
    """Pull the fenced `Topic Card` JSON block out of an extraction output.

    Returns the parsed dict, or `None` if the block is absent or malformed.
    Extraction prompts (v4+) emit the card as a fenced ```json ... ``` block
    after a `## Topic Card` heading.
    """
    match = _TOPIC_CARD_BLOCK_RE.search(extraction_text or "")
    if not match:
        return None
    try:
        parsed = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


@dataclass(frozen=True)
class HookLengthAggregate:
    attribute: str
    n: int
    median_word_count: float
    pass_rate: float
    threshold: int


def aggregate_hook_lengths(
    cards: list[dict[str, str | list[str]]],
    *,
    threshold: int = DEFAULT_HOOK_WORD_THRESHOLD,
    attributes: tuple[str, ...] = DEFAULT_HOOK_ATTRIBUTES,
) -> dict[str, HookLengthAggregate]:
    """Aggregate per-attribute word counts + pass rates across N cards.

    Attributes absent from every card are omitted from the output. For
    `candidate_tie_backs`, each list entry contributes one sample (so a card
    with 6 tiebacks weighs 6× a card with one). Median is over all samples.
    """
    buckets: dict[str, list[HookLengthResult]] = {}
    for card in cards:
        for r in score_hook_lengths(card, threshold=threshold, attributes=attributes):
            key = r.attribute.split("[", 1)[0]
            buckets.setdefault(key, []).append(r)
    return {
        key: HookLengthAggregate(
            attribute=key,
            n=len(results),
            median_word_count=statistics.median(r.word_count for r in results),
            pass_rate=sum(r.passes_threshold for r in results) / len(results),
            threshold=threshold,
        )
        for key, results in buckets.items()
    }


def score_hook_lengths(
    topic_card: dict[str, str | list[str]],
    *,
    threshold: int = DEFAULT_HOOK_WORD_THRESHOLD,
    attributes: tuple[str, ...] = DEFAULT_HOOK_ATTRIBUTES,
) -> list[HookLengthResult]:
    """Per-attribute word count + pass/fail against the hook threshold.

    String attributes produce one `HookLengthResult`; `candidate_tie_backs`
    (list) produces one per entry with `attribute=f"{key}[{i}]"`. Attributes
    not present in `topic_card` are skipped — callers can score partial cards
    without spurious failures. An empty string counts as 0 words → fail.
    Splits on whitespace after stripping a leading markdown bullet (`-`, `*`,
    `•`).
    """
    results: list[HookLengthResult] = []
    for attr in attributes:
        if attr not in topic_card:
            continue
        val = topic_card[attr]
        if isinstance(val, list):
            for i, item in enumerate(val):
                wc = _hook_word_count(item or "")
                results.append(
                    HookLengthResult(
                        attribute=f"{attr}[{i}]",
                        word_count=wc,
                        passes_threshold=0 < wc <= threshold,
                        threshold=threshold,
                    )
                )
        else:
            wc = _hook_word_count(val or "")
            results.append(
                HookLengthResult(
                    attribute=attr,
                    word_count=wc,
                    passes_threshold=0 < wc <= threshold,
                    threshold=threshold,
                )
            )
    return results


# ────────────────────────────────────────────────────────────────────────────
# Combined
# ────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CardQualityScore:
    """Combined card quality score plus per-axis sub-scores for diagnosis."""

    length_compliance: float
    distinctness: float
    specificity: float
    tieback_concreteness: float
    total: float
    violations: dict[str, list[str]]


def combined_card_quality_score(card: TopicCard) -> CardQualityScore:
    """Equal-weighted mean of the four mechanical scorers.

    Equal weighting is the deliberate v1 choice — there is no empirical basis
    yet for differential weighting, and the ranking holds across the three
    fixture cards under uniform weights. If a future regression shows a
    specific axis driving false negatives, revisit.
    """
    lc, lc_v = card_length_compliance_score(card)
    di, di_v = card_distinctness_score(card)
    sp, sp_v = card_specificity_score(card)
    tb, tb_v = card_tieback_concreteness_score(card)
    return CardQualityScore(
        length_compliance=lc,
        distinctness=di,
        specificity=sp,
        tieback_concreteness=tb,
        total=(lc + di + sp + tb) / 4,
        violations={
            "length_compliance": lc_v,
            "distinctness": di_v,
            "specificity": sp_v,
            "tieback_concreteness": tb_v,
        },
    )
