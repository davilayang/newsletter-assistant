import re

from agent.tools.grounding import answer_stats

from eval.merge_gates.answer_faithfulness.schema import GoldItem, ItemOutput

_LEAK = re.compile(r"\[\d+")
_WS = re.compile(r"\s+")


def _norm(s: str) -> str:
    return _WS.sub(" ", s).strip()


def cite_leak(rendered_answer: str) -> bool:
    return bool(_LEAK.search(rendered_answer))


def hygiene(out: ItemOutput, units: list[str]) -> dict:
    from agent.tools.grounding import ContentAnswer

    ca = ContentAnswer(rendered_answer=out.rendered_answer, claims=out.claims)
    return answer_stats(ca, units)


def _gold_units_for(support_substring: str, norm_units: list[str]) -> set[int]:
    sub = _norm(support_substring)
    return {i for i, u in enumerate(norm_units) if sub and sub in u}


def index_correctness(out: ItemOutput, gold: GoldItem, units: list[str]) -> dict:
    norm_units = [_norm(u) for u in units]
    cited: set[int] = set()
    for c in out.claims:
        cited.update(i for i in c.cited_indices if 0 <= i < len(units))
    covered = 0
    scoreable = 0
    unscoreable = 0
    multi = 0
    for mc in gold.must_cover:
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
        "covered_claims": covered,
        "scoreable_claims": scoreable,
        "unscoreable_claims": unscoreable,
        "multi_occurrence_claims": multi,
        "index_correct_rate": covered / scoreable if scoreable else 0.0,
    }
