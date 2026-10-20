import re
import statistics

from core.grounding import answer_stats

from eval.merge_gates.answer_faithfulness.schema import GoldItem, ItemOutput

_LEAK = re.compile(r"\[\d+")
_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


def cite_leak(rendered_answer: str) -> bool:
    return bool(_LEAK.search(rendered_answer))


def hygiene(out: ItemOutput, units: list[str]) -> dict:
    from core.grounding import ContentAnswer

    ca = ContentAnswer(rendered_answer=out.rendered_answer, statements=out.statements)
    return answer_stats(ca, units)


_WORD = re.compile(r"[a-z0-9]+")
# Function words carry no evidence, so they must not make a citation look supported.
_STOP = frozenset(
    "the a an of to in for and or is are was were with on at by as it its that "
    "this be been from they you we not but so if then than how what which who "
    "when".split()
)
# Two shared content words is the weakest overlap that still beats coincidence at
# unit length (~1 sentence); one alone fires on any repeated topic noun.
_MIN_SHARED_WORDS = 2


def _content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in _STOP}


def citation_precision(out: ItemOutput, units: list[str]) -> float:
    """Per statement, the share of its cited units that share vocabulary with the
    statement.

    The recall axis (`index_correctness`) pools citations across statements, so a model
    that tags every statement with every unit scores a perfect 1.0 there. This axis is
    what makes that lose: on the 31-item gold, the real run scores 0.51 while the
    same run with every statement citing every unit scores 0.11, and shifting every
    citation by five units scores 0.19. Lexical, so a correct paraphrase citing
    genuinely-different wording scores low too — read it as a relative floor
    against baseline.json, never as an absolute grounding rate.
    """
    unit_words = [_content_words(u) for u in units]
    per_statement = []
    for statement in out.statements:
        words = _content_words(statement.text)
        cited = [i for i in statement.cited_indices if 0 <= i < len(units)]
        if not cited or not words:
            continue
        supported = sum(
            1 for i in cited if len(words & unit_words[i]) >= _MIN_SHARED_WORDS
        )
        per_statement.append(supported / len(cited))
    return statistics.fmean(per_statement) if per_statement else 0.0


def _gold_units_for(support_substring: str, norm_units: list[str]) -> set[int]:
    sub = _norm(support_substring)
    return {i for i, u in enumerate(norm_units) if sub and sub in u}


def index_correctness(out: ItemOutput, gold: GoldItem, units: list[str]) -> dict:
    norm_units = [_norm(u) for u in units]
    cited: set[int] = set()
    for c in out.statements:
        cited.update(i for i in c.cited_indices if 0 <= i < len(units))
    covered = 0
    scoreable = 0
    unscoreable = 0
    multi = 0
    # load_bearing only, so this axis and the hand-run jury packet
    # (jury.build_labeling_packet, which lists only those) score the same facts.
    for mc in (m for m in gold.must_cover if m.load_bearing):
        gold_units = _gold_units_for(mc.support_substring, norm_units)
        if not gold_units:  # straddles a boundary / didn't survive splitting
            unscoreable += 1
            continue
        scoreable += 1
        if len(gold_units) > 1:
            multi += 1
        if gold_units & cited:
            covered += 1
    return {
        "covered_statements": covered,
        "scoreable_statements": scoreable,
        "unscoreable_statements": unscoreable,
        "multi_occurrence_statements": multi,
        "index_correct_rate": covered / scoreable if scoreable else 0.0,
    }
