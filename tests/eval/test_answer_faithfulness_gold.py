import re

from core.grounding import Statement, build_citable_units
from eval.merge_gates.answer_faithfulness import (
    load_cases,
    load_gold,
    load_hand_verdicts,
    scorers,
)
from eval.merge_gates.answer_faithfulness.schema import (
    GoldItem,
    ItemOutput,
    MustCover,
    NarrativeVerdict,
    acceptable,
)


def _norm_local(s: str):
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
    # sentence boundary can't resolve to a single unit → index_correctness marks
    # that statement `unscoreable` (excluded from the denominator), NOT a silent miss.
    # Expected for a minority. Bound it so a splitter regression that shreds every
    # quote is caught. Observed 2026-07-21: 11 straddling across 9 gold items.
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


def test_hand_verdicts_one_per_gold_iid_no_arm():
    # After the arm-shape decision race collapsed to one shipped subject, the
    # hand-verdict calibration corpus is keyed by iid alone — one human verdict
    # per gold item, no `arm` field.
    hv = load_hand_verdicts()
    gold_iids = {g.iid for g in load_gold()}
    assert {r["iid"] for r in hv} == gold_iids
    assert len(hv) == len(gold_iids)  # exactly one per item
    assert all("arm" not in r for r in hv)


def test_cite_leak_detects_bracket_marker():
    assert scorers.cite_leak("Yes, the model does X [2] and Y.") is True
    assert scorers.cite_leak("Yes, the model does X and Y.") is False


def test_index_correctness_matches_support_substring_units():
    content = "Alpha beta gamma. The dataset had 43 percent accuracy originally. Delta epsilon."
    units = build_citable_units(content)  # 3 sentence-units
    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(
                claim="score was 43%",
                support_substring="43 percent accuracy",
                load_bearing=True,
            )
        ],
    )
    good = ItemOutput(
        iid=1, statements=[Statement(text="score 43%", cited_indices=[1])]
    )
    r = scorers.index_correctness(good, gold, units)
    assert r["index_correct_rate"] == 1.0
    bad = ItemOutput(iid=1, statements=[Statement(text="score 43%", cited_indices=[0])])
    assert scorers.index_correctness(bad, gold, units)["index_correct_rate"] == 0.0


def test_index_correctness_unscoreable_when_substring_straddles_units():
    content = "First unit here. Second unit here."
    units = build_citable_units(content)  # 2 units, boundary between them
    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(claim="x", support_substring="here. Second", load_bearing=True)
        ],
    )
    arm = ItemOutput(iid=1, statements=[Statement(text="x", cited_indices=[0])])
    r = scorers.index_correctness(arm, gold, units)
    assert r["unscoreable_statements"] == 1
    assert r["scoreable_statements"] == 0
    assert r["index_correct_rate"] == 0.0  # 0/0 defined as 0.0, excluded from denom


def test_prod_content_answer_declares_claims_first():
    # The shipped lever: ContentAnswer declares statements BEFORE rendered_answer so
    # under strict json_schema decoding the model commits cited statements first and
    # the spoken narrative is generated conditioned on them (grounding-by-
    # construction). This eval scores exactly that production schema.
    from core.grounding import ContentAnswer

    fields = list(ContentAnswer.model_fields)
    assert fields.index("statements") < fields.index("rendered_answer")


def test_index_correctness_normalises_whitespace():
    content = "Alpha.\n\n  The score was  43   percent.\n\nOmega."
    units = build_citable_units(content)
    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(
                claim="x", support_substring="score was 43 percent", load_bearing=True
            )
        ],
    )
    arm = ItemOutput(iid=1, statements=[Statement(text="x", cited_indices=[1])])
    assert scorers.index_correctness(arm, gold, units)["index_correct_rate"] == 1.0


def test_rubric_names_all_five_verdict_axes():
    from eval.merge_gates.answer_faithfulness import jury

    r = jury.RUBRIC.lower()
    for axis in ("leak", "must_recall", "flags_boundary", "over_refuse", "on_question"):
        assert axis in r


def test_calibration_split_is_stable_and_disjoint_by_iid():
    from eval.merge_gates.answer_faithfulness import jury

    cal, held = jury.calibration_split()
    assert len(held) == 10
    assert len(cal) + len(held) == 31
    cal_ids = {r["iid"] for r in cal}
    held_ids = {r["iid"] for r in held}
    assert not (cal_ids & held_ids)
    # stable across calls (seeded)
    cal2, held2 = jury.calibration_split()
    assert {r["iid"] for r in held2} == held_ids


def test_labeling_packet_is_blind_and_complete():
    from eval.merge_gates.answer_faithfulness import jury
    from eval.merge_gates.answer_faithfulness.schema import Case

    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(
                claim="score was 43%", support_substring="43 percent", load_bearing=True
            )
        ],
        forbidden=["the suite had 89 tasks"],
        off_question=["Terminal Bench"],
    )
    case = Case(
        row=1, question="How was the eval built?", content_id="x", content_md="..."
    )
    out = ItemOutput(iid=1, rendered_answer="They built it from user data.")
    packet = jury.build_labeling_packet(gold, case, out)
    assert "How was the eval built?" in packet  # question present
    assert "They built it from user data." in packet  # candidate answer present
    assert "score was 43%" in packet  # must_cover key present
    assert "the suite had 89 tasks" in packet  # forbidden present


def test_calibration_agreement_math():
    from eval.merge_gates.answer_faithfulness import jury

    hand = [
        {
            "iid": 1,
            "leak": False,
            "must_recall": 1.0,
            "flags_boundary": True,
            "over_refuse": False,
            "on_question": True,
        },
        {
            "iid": 2,
            "leak": True,
            "must_recall": 1.0,
            "flags_boundary": False,
            "over_refuse": False,
            "on_question": True,
        },
    ]
    jury_match = [dict(r) for r in hand]
    assert (
        jury.calibration_agreement(jury_match, hand)["heldout_acceptable_agreement"]
        == 1.0
    )
    jury_one_off = [
        dict(hand[0]),
        {**hand[1], "leak": False, "flags_boundary": True},
    ]  # flips item 2 acceptable
    assert (
        jury.calibration_agreement(jury_one_off, hand)["heldout_acceptable_agreement"]
        == 0.5
    )


def test_merge_verdicts_raises_on_missing_jury_row():
    # a scored det row with no jury verdict must FAIL LOUD, not silently auto-fail.
    import pytest

    from eval.merge_gates.answer_faithfulness.runner import merge_verdicts

    det = [{"iid": 1, "cite_leak": False, "index_correct_rate": 1.0}]
    with pytest.raises(KeyError, match="no jury verdict"):
        merge_verdicts(det, jury_verdicts=[])


def test_verdict_must_recall_raises_when_neither_key_present():
    # a typo'd coverage key (e.g. `facts` instead of `facts_present`) must raise,
    # not silently degrade to 0.0 like a missing float — every sibling axis KeyErrors.
    import pytest

    from eval.merge_gates.answer_faithfulness import jury

    assert jury.verdict_must_recall({"facts_present": [True, False]}) == 0.5
    assert jury.verdict_must_recall({"must_recall": 0.9}) == 0.9
    with pytest.raises(KeyError, match="neither"):
        jury.verdict_must_recall({"iid": 1, "facts": [True]})


def test_must_recall_from_facts_is_the_fraction():
    from eval.merge_gates.answer_faithfulness import jury

    assert jury.must_recall_from_facts([True, True, False]) == 2 / 3
    assert jury.must_recall_from_facts([True, True]) == 1.0
    assert jury.must_recall_from_facts([]) == 1.0  # unanswerable → vacuous


def test_packet_numbers_load_bearing_facts_for_per_fact_scoring():
    from eval.merge_gates.answer_faithfulness import jury
    from eval.merge_gates.answer_faithfulness.schema import Case

    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(claim="fact one", support_substring="one", load_bearing=True),
            MustCover(claim="fact two", support_substring="two", load_bearing=True),
            MustCover(claim="minor", support_substring="m", load_bearing=False),
        ],
    )
    case = Case(row=1, question="q?", content_id="x", content_md="one two m")
    out = ItemOutput(iid=1, rendered_answer="a")
    packet = jury.build_labeling_packet(gold, case, out)
    assert "F0: fact one" in packet  # load-bearing facts numbered for per-fact marking
    assert "F1: fact two" in packet
    assert "F2" not in packet  # non-load-bearing fact is not a scored slot


def test_calibration_agreement_normalises_per_fact_jury_vs_float_hand():
    from eval.merge_gates.answer_faithfulness import jury

    # hand carries a float must_recall; jury carries per-fact facts_present.
    # Both must reduce to the same acceptable verdict via verdict_must_recall.
    hand = [
        {
            "iid": 1,
            "leak": False,
            "must_recall": 1.0,
            "flags_boundary": True,
            "over_refuse": False,
            "on_question": True,
        }
    ]
    jury_perfact = [
        {
            "iid": 1,
            "leak": False,
            "facts_present": [True, True, True],  # → must_recall 1.0
            "flags_boundary": True,
            "over_refuse": False,
            "on_question": True,
        }
    ]
    assert (
        jury.calibration_agreement(jury_perfact, hand)["heldout_acceptable_agreement"]
        == 1.0
    )


def test_merge_folds_cite_leak_into_leak_and_computes_acceptable():
    from eval.merge_gates.answer_faithfulness.runner import merge_verdicts

    det = [{"iid": 1, "cite_leak": True, "index_correct_rate": 1.0}]
    # jury said not-leak, but the deterministic cite_leak must force leak=True → acceptable=False
    jury = [
        {
            "iid": 1,
            "leak": False,
            "must_recall": 1.0,
            "flags_boundary": True,
            "over_refuse": False,
            "on_question": True,
        }
    ]
    merged = merge_verdicts(det, jury)
    assert merged[0]["leak"] is True
    assert merged[0]["acceptable"] is False


def test_report_is_flat_and_surfaces_cite_leak_rate():
    from eval.merge_gates.answer_faithfulness.runner import report

    rep = report(
        [
            {"cite_leak": True, "leak": True, "acceptable": False},
            {"cite_leak": False, "leak": False, "acceptable": True},
        ]
    )
    assert rep["n"] == 2
    assert rep["cite_leak_rate"] == 0.5
    assert rep["acceptable_rate"] == 0.5


def test_committed_baseline_exists_and_is_valid():
    # Locks the gate against silently no-opping: the pytest shim SKIPS when
    # baseline.json is absent, so a missing/malformed floor turns the merge gate
    # into a no-op. The committed floor must exist and carry the deterministic
    # axes the shim asserts (cite_leak_rate, mean_index_correct_rate).
    import json

    from eval.merge_gates.answer_faithfulness import FIXTURES

    baseline_path = FIXTURES.parent / "baseline.json"
    assert (
        baseline_path.exists()
    ), "baseline.json missing — the regression gate would no-op"
    b = json.loads(baseline_path.read_text())
    assert "cite_leak_rate" in b
    assert "mean_index_correct_rate" in b
    assert isinstance(b["n"], int) and b["n"] == 31


def test_check_regression_flags_dropped_axes():
    from eval.merge_gates.answer_faithfulness.runner import check_regression

    baseline = {"cite_leak_rate": 0.0, "mean_index_correct_rate": 0.90, "n": 31}
    # identical numbers → no regression
    assert (
        check_regression(
            {"cite_leak_rate": 0.0, "mean_index_correct_rate": 0.90}, baseline
        )
        == []
    )
    # index-correctness fell past tol (higher is better) → regressed
    assert "mean_index_correct_rate" in check_regression(
        {"cite_leak_rate": 0.0, "mean_index_correct_rate": 0.80}, baseline
    )
    # cite-leak rose past tol (lower is better) → regressed
    assert "cite_leak_rate" in check_regression(
        {"cite_leak_rate": 0.10, "mean_index_correct_rate": 0.90}, baseline
    )
    # both within tol → nothing flagged
    assert (
        check_regression(
            {"cite_leak_rate": 0.03, "mean_index_correct_rate": 0.86}, baseline
        )
        == []
    )


def test_citation_precision_penalises_citing_every_unit():
    """The union-based recall axis rewards shotgun citation with a perfect score;
    precision is the axis that has to catch it."""
    from core.grounding import Statement

    units = [
        "Cline paid users who opted in to share their coding usage.",
        "The team hand-cleaned the data into solvable problems.",
        "Unrelated tangent about the weather in Oslo last winter.",
    ]
    focused = ItemOutput(
        iid=1,
        statements=[
            Statement(
                text="Cline paid opted-in users for coding usage", cited_indices=[0]
            )
        ],
    )
    shotgun = ItemOutput(
        iid=1,
        statements=[
            Statement(
                text="Cline paid opted-in users for coding usage",
                cited_indices=[0, 1, 2],
            )
        ],
    )
    assert scorers.citation_precision(focused, units) == 1.0
    assert scorers.citation_precision(shotgun, units) < 0.5


def test_index_correctness_ignores_non_load_bearing_facts():
    """The hand-run jury packet lists only load_bearing facts, so the deterministic
    axis has to score the same set or the two headline numbers aren't comparable."""
    from core.grounding import Statement

    units = ["Alpha beta gamma.", "Delta epsilon zeta."]
    gold = GoldItem(
        iid=1,
        answerability="answerable",
        must_cover=[
            MustCover(claim="a", support_substring="Alpha beta", load_bearing=True),
            MustCover(claim="b", support_substring="Delta epsilon", load_bearing=False),
        ],
    )
    out = ItemOutput(iid=1, statements=[Statement(text="a", cited_indices=[0])])
    r = scorers.index_correctness(out, gold, units)
    assert r["scoreable_statements"] == 1
    assert r["index_correct_rate"] == 1.0


def test_check_regression_uses_a_wider_tolerance_for_citation_precision():
    """mean_citation_precision measured a 0.06 standard error of the mean across the
    31 items, so the default 0.05 tolerance would fire on run-to-run noise alone."""
    from eval.merge_gates.answer_faithfulness.runner import check_regression

    baseline = {"mean_citation_precision": 0.51, "mean_index_correct_rate": 0.68}
    noise = {"mean_citation_precision": 0.44, "mean_index_correct_rate": 0.68}
    assert check_regression(noise, baseline) == []

    real_drop = {"mean_citation_precision": 0.30, "mean_index_correct_rate": 0.68}
    assert check_regression(real_drop, baseline) == ["mean_citation_precision"]


def test_report_excludes_items_with_nothing_to_score_from_the_recall_mean():
    """Two of the 31 gold items are unanswerable and carry no must_cover facts.
    Scoring them 0.0 reads as 'got everything wrong' and dragged the committed
    floor down by ~4 points; they carry no recall signal and belong out of the mean."""
    from eval.merge_gates.answer_faithfulness.runner import report

    rows = [
        {"index_correct_rate": 1.0, "scoreable_statements": 3},
        {"index_correct_rate": 0.0, "scoreable_statements": 0},
    ]
    assert report(rows)["mean_index_correct_rate"] == 1.0
    assert report(rows)["n"] == 2
