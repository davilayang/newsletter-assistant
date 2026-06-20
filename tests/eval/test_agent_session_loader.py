"""Unit tests for `eval.agent_session.loader`."""

from pathlib import Path

import pytest

from eval.agent_session.loader import (
    fixture_ids,
    load_fixtures,
    resolve_recorded_result,
)


def test_load_fixtures_picks_up_yaml_files(tmp_path: Path):
    (tmp_path / "alpha.yaml").write_text(
        "- name: alpha_case\n" "  turns:\n" "    - role: user\n" "      content: 'hi'\n"
    )
    (tmp_path / "beta.yaml").write_text(
        "- name: beta_case\n"
        "  turns:\n"
        "    - role: user\n"
        "      content: 'hello'\n"
    )
    fixtures = load_fixtures(tmp_path)
    assert {f["name"] for f in fixtures} == {"alpha_case", "beta_case"}


def test_load_fixtures_uses_default_dir_when_none():
    fixtures = load_fixtures()
    assert isinstance(fixtures, list)


def test_fixture_ids_returns_names_in_order():
    fixtures = [{"name": "a"}, {"name": "b"}]
    assert fixture_ids(fixtures) == ["a", "b"]


def test_resolve_recorded_result_raises_until_pr_e():
    with pytest.raises(NotImplementedError) as exc:
        resolve_recorded_result(
            tool_name="ask_about_content",
            session_id="newsletter-abc",
            turn_ordinal=3,
        )
    assert "PR E" in str(exc.value)
    assert "from_session" in str(exc.value)
