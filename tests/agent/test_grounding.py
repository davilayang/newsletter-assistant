from agent.tools.grounding import build_citable_units


def test_build_citable_units_splits_and_strips():
    md = "First sentence here. Second one follows!\n\n  Third?  "
    assert build_citable_units(md) == [
        "First sentence here.",
        "Second one follows!",
        "Third?",
    ]


def test_build_citable_units_empty_input():
    assert build_citable_units("   \n  ") == []


def test_build_citable_units_windows_unpunctuated_transcript():
    # Safety-net guard for the legacy unpunctuated-caption case (May-2026 rows like
    # youtube::Il-hzD6CRnw, 72KB/~4 periods). Recent captions are structured upstream
    # by kp-fetcher so this rarely fires — but a bad caption must NOT collapse to 1 unit.
    blob = "word " * 400  # ~2000 chars, ZERO sentence marks
    units = build_citable_units(blob)
    assert len(units) > 1  # not one blob
    assert all(len(u) <= 500 for u in units)  # each unit localises a citation
