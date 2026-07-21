import json

from pathlib import Path

from eval.benchmark.answer_faithfulness.schema import Case, GoldItem

FIXTURES = Path(__file__).parent / "fixtures"


def load_gold() -> list[GoldItem]:
    with open(FIXTURES / "gold.jsonl") as f:
        return [GoldItem.model_validate_json(line) for line in f if line.strip()]


def load_cases() -> dict[int, Case]:
    out: dict[int, Case] = {}
    with open(FIXTURES / "cases.jsonl") as f:
        for line in f:
            if line.strip():
                c = Case.model_validate_json(line)
                out[c.row] = c
    return out


def load_hand_verdicts() -> list[dict]:
    with open(FIXTURES / "hand_verdicts.jsonl") as f:
        return [json.loads(line) for line in f if line.strip()]


from eval.benchmark.answer_faithfulness.arms import run_shipped  # noqa: E402
from eval.benchmark.answer_faithfulness.runner import (  # noqa: E402
    check_regression,
    merge_verdicts,
    report,
    run_and_score_deterministic,
)

__all__ = [
    "load_gold",
    "load_cases",
    "load_hand_verdicts",
    "FIXTURES",
    "run_shipped",
    "run_and_score_deterministic",
    "merge_verdicts",
    "report",
    "check_regression",
]
