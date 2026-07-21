from eval.benchmark.answer_quality import load_cases, load_gold, load_hand_verdicts
from eval.benchmark.answer_quality.schema import (
    GoldItem,
    MustCover,
    NarrativeVerdict,
    acceptable,
)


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


def test_every_support_substring_survives_unit_splitting():
    # gold immutability + index_correctness precondition: the support_substring is
    # copied verbatim from source. It must not only be in raw content_md — it must
    # survive `build_citable_units` intact (land inside a single unit after
    # whitespace-normalisation), else index_correctness can never resolve it to a
    # gold unit and silently scores every citation of it as a miss. This is the
    # real risk codex flagged (splitter breaks mid-quote); raw-content check alone
    # misses it.
    import re

    from agent.tools.grounding import build_citable_units

    def _norm(
        s: str,
    ) -> str:  # local: scorers._norm doesn't exist until Task 4 (same logic)
        return re.sub(r"\s+", " ", s).strip()

    gold = load_gold()
    cases = load_cases()
    misses = []
    for g in gold:
        units = [_norm(u) for u in build_citable_units(cases[g.iid].content_md)]
        for mc in g.must_cover:
            if not mc.support_substring:
                continue
            sub = _norm(mc.support_substring)
            if not any(sub in u for u in units):
                misses.append((g.iid, mc.support_substring[:40]))
    # A miss here is a gold-quality signal — surface to the human, do NOT edit the
    # gold to pass. Some substrings may legitimately straddle a unit boundary; those
    # become `unscoreable` in index_correctness (Task 4), not silent misses.
    assert not misses, f"support_substring does not survive unit-splitting: {misses}"


def test_hand_verdicts_cover_c_and_d_for_each_gold_iid():
    hv = load_hand_verdicts()
    gold_iids = {g.iid for g in load_gold()}
    by_arm = {"C": set(), "D": set()}
    for r in hv:
        by_arm[r["arm"]].add(r["iid"])
    assert by_arm["C"] == gold_iids
    assert by_arm["D"] == gold_iids
