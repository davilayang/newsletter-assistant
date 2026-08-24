import pytest

from core.verification import StatementVerdict
from eval.grader_validation.statement_faithfulness import explode, label_io

pytestmark = pytest.mark.statement_faithfulness


def test_explode_one_harvested_claim_per_emitted_claim_with_tags():
    row = {
        "iid": 1,
        "arm": "D",
        "statements": [
            {"text": "a", "cited_indices": [0]},  # cited, valid
            {"text": "b", "cited_indices": []},  # uncited
            {"text": "c", "cited_indices": [99]},  # dangling (only 2 units)
        ],
    }
    hc = explode(row, "cid", units=["u0", "u1"], polarity="negative")
    assert len(hc) == 3
    assert hc[0].stratum_tags == ["neg_polarity"]
    assert "uncited" in hc[1].stratum_tags
    assert "dangling" in hc[2].stratum_tags
    assert all(c.source_arm == "D" and c.iid == 1 and c.content_id == "cid" for c in hc)


def test_labeling_packet_is_blind_and_complete():
    statement = {
        "statement_text": "X causes Y",
        "source_arm": "D",
        "cited_indices": [1],
        "stratum_tags": ["neg_polarity"],
    }
    p = label_io.build_labeling_packet(
        statement, "Does the source say X?", ["u zero", "u one"]
    )
    assert "X causes Y" in p
    assert "Does the source say X?" in p
    assert "[0] u zero" in p and "[1] u one" in p
    # blind: no arm name, no stratum tag, no cited_indices leak
    assert (
        "source_arm" not in p and "neg_polarity" not in p and "cited_indices" not in p
    )


def test_pilot_gold_loads_and_joins_to_claims():
    gold = label_io.load_pilot_gold()
    statement_ids = {c["pilot_id"] for c in label_io.load_pilot_statements()}
    assert len(gold) == 26
    assert set(gold) <= statement_ids  # every gold label joins to a statement
    assert all(v.label in ("ground", "hedge", "reject") for v in gold.values())


def test_screen_gold_loads_and_joins_to_claims():
    gold = label_io.load_screen_gold()
    statement_ids = {c["statement_id"] for c in label_io.load_screen_statements()}
    assert len(gold) == 100
    assert set(gold) == statement_ids  # every statement labeled, every label joins
    assert all(v.label in ("ground", "hedge", "reject") for v in gold.values())


def test_ternary_agreement_kappa():
    a = {
        0: StatementVerdict(label="ground"),
        1: StatementVerdict(label="reject"),
        2: StatementVerdict(label="hedge"),
    }
    assert label_io.ternary_agreement(a, a)["kappa"] == 1.0
    b = {
        0: StatementVerdict(label="ground"),
        1: StatementVerdict(label="hedge"),
        2: StatementVerdict(label="hedge"),
    }
    r = label_io.ternary_agreement(a, b)
    assert r["raw_agreement"] == 2 / 3
    assert r["kappa"] < 1.0
