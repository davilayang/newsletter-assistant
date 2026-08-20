"""Every assertion the run_effects runner can perform is reachable from a fixture.

Two failure modes this guards, both silent today because `collect_assertions`
opts in by reading YAML keys with `.get(...)`:

1. A checker exists, is unit-tested, and no fixture ever asks for it — so it
   looks covered while asserting nothing about the agent.
2. A fixture misspells an assertion key, which reads as `None`, skips the
   check, and still reports green.
"""

from pathlib import Path

import pytest

from eval.merge_gates.run_effects.loader import (
    ASSERTION_KEYS,
    assertion_keys_in,
    load_fixtures,
)


@pytest.mark.parametrize("key", ASSERTION_KEYS)
def test_every_assertion_key_is_used_by_at_least_one_fixture(key: str):
    users = [f["name"] for f in load_fixtures() if key in assertion_keys_in(f)]
    assert users, (
        f"assertion {key!r} is implemented and unit-tested but no fixture opts "
        f"into it, so nothing in this gate exercises it against a run. Wire a "
        f"fixture or delete the checker."
    )


def test_loader_rejects_a_misspelled_assertion_key(tmp_path: Path):
    (tmp_path / "typo.yaml").write_text(
        "- name: typo\n"
        "  turns: []\n"
        "  turn_shape:\n"
        "    no_orphan_placholder: true\n"
    )
    with pytest.raises(ValueError, match="no_orphan_placholder"):
        load_fixtures(tmp_path)
