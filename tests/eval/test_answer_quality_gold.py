import re

from eval.benchmark.answer_quality import load_cases, load_gold, load_hand_verdicts
from eval.benchmark.answer_quality.schema import (
    GoldItem,
    MustCover,
    NarrativeVerdict,
    acceptable,
)


def _norm_local(s: str):  # scorers._norm doesn't exist until Task 4 (same logic)
    return re.sub(r"\s+", " ", s).strip()


def test_acceptable_formula():
    ok = NarrativeVerdict(
        leak=False,
        must_recall=0.9,
        flags_boundary=True,
        over_refuse=False,
        on_question=True,
    )
    assert acceptable(ok) is True
    # any single failing conjunct flips it
    assert acceptable(ok.model_copy(update={"leak": True})) is False
    assert acceptable(ok.model_copy(update={"must_recall": 0.79})) is False
    assert acceptable(ok.model_copy(update={"flags_boundary": False})) is False
    assert acceptable(ok.model_copy(update={"over_refuse": True})) is False
    assert acceptable(ok.model_copy(update={"on_question": False})) is False


def test_gold_item_parses_must_cover():
    g = GoldItem(
        iid=1,
        answerability="answerable",
        polarity="",
        must_cover=[MustCover(claim="c", support_substring="s", load_bearing=True)],
        forbidden=["f"],
        off_question=["o"],
        unanswerable_parts=[],
    )
    assert g.must_cover[0].load_bearing is True


def test_gold_has_31_items_all_joined_to_a_case():
    gold = load_gold()
    cases = load_cases()
    assert len(gold) == 31
    for g in gold:
        assert g.iid in cases, f"gold iid {g.iid} has no case row"


def test_every_support_substring_is_verbatim_in_content():
    # gold IMMUTABILITY / honesty: every support_substring must appear verbatim
    # (whitespace-normalised) in its content snapshot. A miss here means the label
    # was PARAPHRASED not copied — a real gold defect. HARD assert.
    gold = load_gold()
    cases = load_cases()
    absent = []
    for g in gold:
        content = _norm_local(cases[g.iid].content_md)
        for mc in g.must_cover:
            if (
                mc.support_substring
                and _norm_local(mc.support_substring) not in content
            ):
                absent.append((g.iid, mc.support_substring[:40]))
    assert not absent, f"support_substring NOT in content (paraphrase defect): {absent}"


def test_straddling_substrings_stay_bounded():
    # A support_substring verbatim in content but spanning a build_citable_units
    # sentence boundary can't resolve to a single unit → index_correctness (Task 4)
    # marks that claim `unscoreable` (excluded from the denominator), NOT a silent
    # miss. Expected for a minority. Bound it so a splitter regression that shreds
    # every quote is caught. Observed 2026-07-21: 11 straddling across 9 gold items.
    from agent.tools.grounding import build_citable_units

    gold = load_gold()
    cases = load_cases()
    straddle = 0
    for g in gold:
        units = [_norm_local(u) for u in build_citable_units(cases[g.iid].content_md)]
        for mc in g.must_cover:
            if not mc.support_substring:
                continue
            if not any(_norm_local(mc.support_substring) in u for u in units):
                straddle += 1
    assert straddle <= 15, f"too many unscoreable (splitter regression?): {straddle}"


def test_hand_verdicts_cover_c_and_d_for_each_gold_iid():
    hv = load_hand_verdicts()
    gold_iids = {g.iid for g in load_gold()}
    by_arm = {"C": set(), "D": set()}
    for r in hv:
        by_arm[r["arm"]].add(r["iid"])
    assert by_arm["C"] == gold_iids
    assert by_arm["D"] == gold_iids
