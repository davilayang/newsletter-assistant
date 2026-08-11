"""The spoken-turn verdict must survive the judge stringifying its own output.

Observed against a real production turn (session newsletter-d6d7b5d8dd19): the
model returned the whole verdict object as a JSON *string* in the `sentences`
field instead of a list. Strict parsing dropped the turn, and the scorer's
per-turn try swallowed it — a silent hole in the score rather than a visible
failure.
"""

from core.verification import SpokenTurnVerdict


def test_verdict_accepts_a_stringified_payload():
    raw = '{"sentences":[{"sentence":"A sentence.","label":"distorted"}]}'
    verdict = SpokenTurnVerdict(sentences=raw)
    assert [s.label for s in verdict.sentences] == ["distorted"]
