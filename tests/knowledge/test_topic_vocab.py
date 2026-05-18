# tests/knowledge/test_topic_vocab.py

from knowledge.topic_vocab import TOPIC_ATTRIBUTES


def test_topic_attributes_is_set() -> None:
    assert isinstance(TOPIC_ATTRIBUTES, set)


def test_topic_attributes_contains_phase2_keys() -> None:
    assert TOPIC_ATTRIBUTES == {
        "title",
        "core_mechanism",
        "best_example",
        "second_example",
        "main_tension",
        "transferable_pattern",
        "candidate_tie_backs",
    }


def test_topic_attributes_all_strings() -> None:
    assert all(isinstance(a, str) for a in TOPIC_ATTRIBUTES)
