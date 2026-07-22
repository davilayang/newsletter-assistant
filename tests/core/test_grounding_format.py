from core.grounding_format import format_numbered_source


def test_numbers_units_zero_indexed_newline_joined():
    assert format_numbered_source(["a", "b", "c"]) == "[0] a\n[1] b\n[2] c"


def test_empty_units_is_empty_string():
    assert format_numbered_source([]) == ""
