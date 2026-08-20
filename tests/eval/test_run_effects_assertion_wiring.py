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


@pytest.mark.parametrize(
    "block",
    [
        "  turn_shape:\n    no_orphan_placeholder: false\n",
        "  resilience:\n    tool_retry_count: {}\n",
        "  response_must_not_contain: []\n",
        "  tool_argument_shape: {}\n",
    ],
)
def test_loader_rejects_an_assertion_declared_with_a_falsy_value(
    tmp_path: Path, block: str
):
    # The runner opts in on truthiness, so each of these declares an assertion
    # and then skips it. The last two are top-level blocks rather than nested
    # keys, and were accepted until this case was added.
    (tmp_path / "off.yaml").write_text("- name: off\n  turns: []\n" + block)
    with pytest.raises(ValueError, match="falsy"):
        load_fixtures(tmp_path)


def test_loader_rejects_a_misspelled_top_level_key(tmp_path: Path):
    (tmp_path / "typo.yaml").write_text(
        "- name: typo\n"
        "  turns: []\n"
        "  response_must_not_contians:\n"
        "    - What stuck with you\n"
    )
    with pytest.raises(ValueError, match="response_must_not_contians"):
        load_fixtures(tmp_path)


def test_loader_rejects_a_misspelled_tool_argument_rule(tmp_path: Path):
    # `check_forbid_string_booleans` reads this rule name and defaults to an
    # empty list, so a typo here checks nothing and passes.
    (tmp_path / "typo.yaml").write_text(
        "- name: typo\n"
        "  turns: []\n"
        "  tool_argument_shape:\n"
        "    fetch_user_content:\n"
        "      forbid_string_boolens: [bypass_truncation]\n"
    )
    with pytest.raises(ValueError, match="forbid_string_boolens"):
        load_fixtures(tmp_path)


def test_loader_rejects_a_misspelled_assertion_key(tmp_path: Path):
    (tmp_path / "typo.yaml").write_text(
        "- name: typo\n"
        "  turns: []\n"
        "  turn_shape:\n"
        "    no_orphan_placholder: true\n"
    )
    with pytest.raises(ValueError, match="no_orphan_placholder"):
        load_fixtures(tmp_path)
