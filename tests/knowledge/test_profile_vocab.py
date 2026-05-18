# tests/knowledge/test_profile_vocab.py

from knowledge.profile_vocab import PROFILE_ATTRIBUTES


def test_profile_attributes_is_set() -> None:
    assert isinstance(PROFILE_ATTRIBUTES, set)


def test_profile_attributes_contains_phase1_keys() -> None:
    assert PROFILE_ATTRIBUTES == {
        "role",
        "project",
        "expertise",
        "curiosity",
        "preference",
    }


def test_profile_attributes_all_strings() -> None:
    assert all(isinstance(a, str) for a in PROFILE_ATTRIBUTES)
