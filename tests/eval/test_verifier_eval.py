from pathlib import Path

from eval.benchmark.verifier.runner import load_verifier_golden

_FIXTURE = (
    Path(__file__).resolve().parents[1].parent
    / "packages"
    / "eval"
    / "src"
    / "eval"
    / "benchmark"
    / "verifier"
    / "fixtures"
    / "verifier_golden.yaml"
)


def test_load_verifier_golden_parses_items():
    items = load_verifier_golden(_FIXTURE)
    assert len(items) >= 1
    for it in items:
        assert it.content_id and it.question
        assert it.expect in {"grounded", "hedge", "refuse"}
        assert it.split in {"dev", "held_out", "adversarial", "layer1_gap"}
