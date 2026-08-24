from core.grounding import (
    ContentAnswer,
    Statement,
    answer_stats,
    build_citable_units,
    compose_answer_instruction,
)


def test_answer_stats_counts_and_coverage():
    units = ["u0", "u1", "u2", "u3"]
    ans = ContentAnswer(
        rendered_answer="x",
        statements=[
            Statement(text="a", cited_indices=[0, 1]),
            Statement(text="b", cited_indices=[]),  # uncited
            Statement(text="c", cited_indices=[99]),  # dangling
        ],
    )
    s = answer_stats(ans, units)
    assert s["statement_count"] == 3
    assert s["uncited_count"] == 1
    assert s["dangling_count"] == 1
    assert s["coverage"] == 0.5  # distinct valid cited units {0,1} / 4


def test_answer_instruction_has_question_and_schema_markers():
    out = compose_answer_instruction("How many GPUs?")
    assert "Question: How many GPUs?" in out
    assert "rendered_answer" in out
    assert "statements" in out
    assert "[i]" in out
    assert out.startswith("Answer the user")  # source-answer shaping still leads


def test_shipped_ask_instruction_forbids_citation_markers_in_speech():
    # Citation-marker leak fix: the shipped ask_about_content instruction must
    # forbid `[i]` citation markers in the spoken `rendered_answer`. The old
    # base_v1 free-narrative shape had no such directive, so the voice read
    # markers aloud on ~40% of answers (measured on 72 prod items, 2026-07-21
    # answer-quality gold).
    out = compose_answer_instruction("What is X?").lower()
    assert "no `[i]` markers" in out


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
