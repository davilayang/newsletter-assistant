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
