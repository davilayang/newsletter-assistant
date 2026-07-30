"""Pure scoring core for the verdict-primitive calibration harness.

Judge-vs-gold agreement over ternary {ground, hedge, reject} labels. The
LLM judge call is I/O tested elsewhere; this covers the deterministic
metrics the gate reads (leak-recall, kappa, confusion).
"""

from eval.grader_validation.claim_faithfulness.calibrate import score_agreement
from pytest import approx


def test_leak_recall_is_reject_class_recall():
    # leak-recall = of the claims gold marks `reject` (fabrication/leak),
    # how many the judge also rejects. 1 of 2 caught → 0.5.
    pairs = [("reject", "reject"), ("reject", "ground"), ("ground", "ground")]
    report = score_agreement(pairs)
    assert report.leak_recall == 0.5


def test_kappa_perfect_agreement_is_one():
    pairs = [("ground", "ground"), ("reject", "reject"), ("hedge", "hedge")]
    assert score_agreement(pairs).kappa == 1.0


def test_kappa_known_value():
    # 5 ground + 5 reject; judge flips one each way. po=0.8, pe=0.5 → k=0.6.
    pairs = (
        [("ground", "ground")] * 4
        + [("ground", "reject")]
        + [("reject", "reject")] * 4
        + [("reject", "ground")]
    )
    assert score_agreement(pairs).kappa == approx(0.6)


def test_confusion_counts_gold_by_judge():
    pairs = [("ground", "ground"), ("ground", "reject"), ("reject", "reject")]
    conf = score_agreement(pairs).confusion
    assert conf[("ground", "ground")] == 1
    assert conf[("ground", "reject")] == 1
    assert conf[("reject", "reject")] == 1
    assert conf[("hedge", "ground")] == 0  # absent pairs read as 0
