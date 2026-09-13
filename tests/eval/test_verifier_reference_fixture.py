"""Frozen reference fixture for the grounding verify code (Rule 2 isolation).

Asserts the DETERMINISTIC lexical verdict of `verify_grounding` against
hand-authored (units, claim, cited_indices) → known-verdict cases, apart from the
LLM decompose it normally consumes. If a future edit to the lexical matcher changes
one of these verdicts, this fails — so a "verify miss" on the full gold set can be
attributed to the matcher vs the decompose.

The cases are the arm-boundary discriminators: mis-cite (align axis), number
paraphrase (verify over-refuse), meaning-drift (verify over-accept), absent (leak).
The `sem_correct` column is the entailment TARGET (not code-asserted — semantic is an
LLM call, not deterministic); only the `lex` column is checked here.
"""

import json
from pathlib import Path

import pytest

from agent.tools.grounding import Claim, GroundedAnswer, verify_grounding

FIXTURE = (
    Path(__file__).parents[2]
    / "packages/eval/src/eval/benchmark/verifier/fixtures/gold/reference_fixture.jsonl"
)


def _lex_verdict(units: list[str], claim_text: str, cited: list[int]) -> str:
    res = verify_grounding(
        GroundedAnswer(
            rendered_answer=claim_text,
            claims=[Claim(text=claim_text, cited_indices=cited)],
        ),
        units,
    )
    return (
        "grounded"
        if res.grounded_claims and not res.ungrounded_claims
        else "ungrounded"
    )


def _cases() -> list[dict]:
    return [
        json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()
    ]


@pytest.mark.parametrize("case", _cases(), ids=lambda c: c["id"])
def test_reference_fixture_lexical_verdict(case: dict) -> None:
    # trust-then-verify: check only the cited unit(s), as authored.
    trust = _lex_verdict(case["units"], case["claim"], case["cited"])
    # verify-all: check the whole source (cited = every unit).
    verify_all = _lex_verdict(
        case["units"], case["claim"], list(range(len(case["units"])))
    )
    assert trust == case["lex"]["trust"], f"{case['id']} trust-then-verify+lexical"
    assert verify_all == case["lex"]["verifyall"], f"{case['id']} verify-all+lexical"
