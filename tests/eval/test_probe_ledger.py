"""The committed ledger matches the corpus, in both directions.

The gap this closes: on 2026-09-11 a probe was deleted by a bad text slice and
the full suite reported 1512 passed. Every check that existed asked a question
about the probes that were *present* — do their ids resolve, is their input
shaped like production, do they open like a session — and a deleted probe
answers all of those vacuously. Nothing asked whether a rule that had a guard
still had one.

Two failures this catches, both from that class:

- a probe disappears, so its name vanishes from the rendered side and the diff
  fails
- a rule loses its last probe, so its `probes:` map empties and the diff fails

Deliberately NOT locked here: case counts, turn counts, gate_state, which
narrative a probe reads. A probe gaining a case is not a regression, and locking
it would churn the file on every legitimate edit until nobody read the diff —
which is how a check stops being one.
"""

from eval.merge_gates.turn_decisions.ledger import LEDGER_PATH, guards, render


def test_ledger_matches_the_corpus():
    committed = LEDGER_PATH.read_text()
    fresh = render()
    assert committed == fresh, (
        f"{LEDGER_PATH.name} is out of date with the fixtures.\n\n"
        "Regenerate with `uv run poe ledger`, then read the diff before "
        "committing it — a probe or a rule leaving the ledger is the thing "
        "this test exists to make visible, not a formality to re-render past."
    )


def test_the_ledger_covers_the_step_sequence_surface_too():
    """A rule guarded only by a step-sequence fixture must still show a guard.

    Both surfaces gate the same prompt, so a ledger reading only `turn_decisions`
    reports a rule as unguarded when the other surface holds it — and, worse,
    reports no change when that other surface's last fixture is deleted. The
    blind spot this whole file exists to close would simply move.
    """
    rules = guards()
    assert "action.lookup_without_asking" in rules, (
        "no fixture guards `action.lookup_without_asking`; it is held by "
        "run_effects' queue_item_request, so the ledger is not reading that "
        "surface."
    )
    holders = rules["action.lookup_without_asking"]
    assert any(
        "run_effects" in src for src in holders.values()
    ), f"expected a run_effects fixture among the guards, got {holders}"
