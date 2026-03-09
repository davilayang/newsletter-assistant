# tests/knowledge/test_the_batch.py

from datetime import date

from knowledge.parsers.the_batch import (
    extract_web_view_url,
    parse_the_batch_html,
)
from knowledge.store import get_newsletters, upsert_newsletter

# ---------------------------------------------------------------------------
# Minimal but realistic HTML fragments
# ---------------------------------------------------------------------------

_SAMPLE_HTML = """
<html><body>
<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <div style="text-align:center">
      <a href="#" style="color:#f53b0d">Subscribe</a>
      <a href="mailto:x">Submit a tip</a>
    </div>
    <p>Dear friends,</p>
    <p>Here is the letter content with a <a href="https://example.com">link</a>.</p>
    <p>Keep building!</p>
    <p>Andrew</p>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h2>A MESSAGE FROM DEEPLEARNING.AI</h2>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <p>Now available: "Build and Train an LLM with JAX." <a href="#">Enroll now</a></p>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h1>News</h1>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h1>Big AI Breakthrough</h1>
    <p>Researchers at <a href="https://example.com/lab">Example Lab</a> announced a new model.</p>
    <p><b>Why it matters:</b> This changes everything.</p>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h1>Robot Learns to Cook</h1>
    <p>A robot learned to prepare meals using <a href="https://example.com/paper">reinforcement learning</a>.</p>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h1>Learn More About AI With Data Points!</h1>
    <p>Subscribe today!</p>
  </div>
</div>

<div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_module">
  <div class="hs_cos_wrapper hs_cos_wrapper_widget hs_cos_wrapper_type_rich_text">
    <h1>Work With Andrew Ng</h1>
    <p>Join the teams!</p>
  </div>
</div>

<p>Unsubscribe | Manage preferences</p>
</body></html>
"""


def test_parse_returns_markdown_string() -> None:
    result = parse_the_batch_html(_SAMPLE_HTML)
    assert isinstance(result, str)
    assert len(result) > 0


def test_parse_contains_section_titles() -> None:
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert "Big AI Breakthrough" in md
    assert "Robot Learns to Cook" in md


def test_parse_contains_andrew_letter() -> None:
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert "## Letter from Andrew Ng" in md
    assert "Dear friends" in md


def test_parse_filters_trivial_sections() -> None:
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert "## News\n" not in md
    assert "Work With Andrew Ng" not in md
    assert "Learn More About AI With Data Points!" not in md


def test_parse_preserves_hyperlinks() -> None:
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert "[Example Lab](https://example.com/lab)" in md


def test_parse_letter_preserves_hyperlinks() -> None:
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert "[link](https://example.com)" in md


def test_parse_empty_html() -> None:
    assert parse_the_batch_html("") == ""
    assert parse_the_batch_html("<html><body></body></html>") == ""


def test_parse_no_sections() -> None:
    html = "<html><body><p>Hello world</p></body></html>"
    assert parse_the_batch_html(html) == ""


def test_section_count() -> None:
    """Letter + 2 real sections = 3 ## headers total."""
    md = parse_the_batch_html(_SAMPLE_HTML)
    assert md.count("## ") == 3


# ---------------------------------------------------------------------------
# extract_web_view_url tests
# ---------------------------------------------------------------------------


def test_extract_web_view_url_found() -> None:
    html = '<html><body><a href="https://info.deeplearning.ai/e3t/xxx">View in browser</a></body></html>'
    assert extract_web_view_url(html) == "https://info.deeplearning.ai/e3t/xxx"


def test_extract_web_view_url_not_found() -> None:
    html = "<html><body><p>No link here</p></body></html>"
    assert extract_web_view_url(html) is None


def test_extract_web_view_url_empty() -> None:
    assert extract_web_view_url("") is None


# ---------------------------------------------------------------------------
# store tests (unified newsletters table)
# ---------------------------------------------------------------------------


def test_upsert_and_query(tmp_path) -> None:
    db = tmp_path / "test.db"
    upsert_newsletter(
        source_key="the_batch",
        newsletter_date=date(2026, 3, 6),
        subject="The Batch - 2026-03-06",
        content_md="# Test\n\nSome content.",
        db_path=db,
    )
    rows = get_newsletters("the_batch", db_path=db)
    assert len(rows) == 1
    assert rows[0].subject == "The Batch - 2026-03-06"
    assert rows[0].newsletter_date == date(2026, 3, 6)


def test_upsert_idempotent(tmp_path) -> None:
    db = tmp_path / "test.db"
    upsert_newsletter(
        source_key="the_batch",
        newsletter_date=date(2026, 3, 6),
        subject="Test",
        content_md="v1",
        db_path=db,
    )
    upsert_newsletter(
        source_key="the_batch",
        newsletter_date=date(2026, 3, 6),
        subject="Test",
        content_md="v2",
        db_path=db,
    )
    rows = get_newsletters("the_batch", db_path=db)
    assert len(rows) == 1
    assert rows[0].content_md == "v2"


def test_get_newsletters_since(tmp_path) -> None:
    db = tmp_path / "test.db"
    upsert_newsletter(
        source_key="the_batch",
        newsletter_date=date(2026, 1, 1),
        subject="Old",
        content_md="old",
        db_path=db,
    )
    upsert_newsletter(
        source_key="the_batch",
        newsletter_date=date(2026, 3, 6),
        subject="New",
        content_md="new",
        db_path=db,
    )
    rows = get_newsletters("the_batch", since=date(2026, 3, 1), db_path=db)
    assert len(rows) == 1
    assert rows[0].subject == "New"
