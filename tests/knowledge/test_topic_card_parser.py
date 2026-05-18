# tests/knowledge/test_topic_card_parser.py

from knowledge.topic_card_parser import parse_topic_card


def test_parse_topic_card_from_extraction_output() -> None:
    extraction = """## Core idea
Something.

## Topic Card
```json
{
  "title": "Article X",
  "core_mechanism": "Y mechanism",
  "candidate_tie_backs": ["dbt models", "Airflow retries"]
}
```
"""
    card = parse_topic_card(extraction)
    assert card == {
        "title": "Article X",
        "core_mechanism": "Y mechanism",
        "candidate_tie_backs": ["dbt models", "Airflow retries"],
    }


def test_parse_topic_card_handles_malformed_json() -> None:
    """Invalid JSON returns {} (extraction does NOT fail)."""
    extraction = """## Topic Card
```json
{ not valid json at all
```
"""
    assert parse_topic_card(extraction) == {}


def test_parse_topic_card_missing_section_returns_empty() -> None:
    """No `## Topic Card` section → empty dict."""
    extraction = """## Core idea
Some text but no card section.
"""
    assert parse_topic_card(extraction) == {}


def test_parse_topic_card_skips_unknown_keys() -> None:
    """Vocab rejection: unknown keys dropped + logged; valid keys retained."""
    extraction = """## Topic Card
```json
{
  "title": "Article X",
  "totally_made_up_field": "ignored",
  "core_mechanism": "Y mechanism"
}
```
"""
    card = parse_topic_card(extraction)
    assert card == {"title": "Article X", "core_mechanism": "Y mechanism"}


def test_parse_topic_card_accepts_bare_json_block() -> None:
    """`## Topic Card` followed by a JSON object without ```json fence."""
    extraction = """## Topic Card
{
  "title": "X"
}
"""
    card = parse_topic_card(extraction)
    assert card == {"title": "X"}


def test_parse_topic_card_accepts_single_line_json() -> None:
    """Bare JSON on a single line right after the heading (regression: the
    original regex required a newline before `}`)."""
    extraction = '## Topic Card\n{"title": "X", "core_mechanism": "Y"}\n'
    card = parse_topic_card(extraction)
    assert card == {"title": "X", "core_mechanism": "Y"}


def test_parse_topic_card_accepts_single_line_json_no_trailing_newline() -> None:
    """Bare JSON, no fence, no trailing newline — the most-stripped shape."""
    extraction = '## Topic Card\n{"title": "X"}'
    card = parse_topic_card(extraction)
    assert card == {"title": "X"}


def test_parse_topic_card_ignores_trailing_prose_after_json() -> None:
    """Prose after the JSON object must not break the parse."""
    extraction = """## Topic Card
{"title": "X"}

That was the topic card. Anything else?
"""
    card = parse_topic_card(extraction)
    assert card == {"title": "X"}
