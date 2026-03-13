"""Tests for the markdown-aware chunking module."""

from pipeline.chunking import chunk_markdown


def test_single_short_paragraph():
    """Content shorter than chunk size stays as one chunk."""
    chunks = chunk_markdown("Just a short paragraph.")
    assert len(chunks) == 1
    assert chunks[0].text == "Just a short paragraph."
    assert chunks[0].heading == ""
    assert chunks[0].index == 0


def test_preserves_heading_context():
    """Each chunk includes its nearest heading ancestor."""
    text = "# My Heading\n\nSome content under the heading."
    chunks = chunk_markdown(text)
    assert len(chunks) == 1
    assert chunks[0].text.startswith("# My Heading")
    assert chunks[0].heading == "# My Heading"


def test_splits_at_heading_boundaries():
    """Different heading sections produce separate chunks."""
    text = (
        "# Section A\n\nContent for section A.\n\n"
        "## Section B\n\nContent for section B.\n\n"
        "## Section C\n\nContent for section C."
    )
    chunks = chunk_markdown(text)
    assert len(chunks) == 3
    assert chunks[0].heading == "# Section A"
    assert chunks[1].heading == "## Section B"
    assert chunks[2].heading == "## Section C"


def test_sequential_indices():
    """Chunks are assigned sequential indices starting from 0."""
    text = "# A\n\nPara.\n\n# B\n\nPara.\n\n# C\n\nPara."
    chunks = chunk_markdown(text)
    indices = [c.index for c in chunks]
    assert indices == list(range(len(chunks)))


def test_oversized_paragraph_gets_hard_split():
    """A single paragraph larger than chunk_tokens gets split."""
    # 50 tokens = 200 chars; create a 500-char paragraph
    big_para = "word " * 100  # 500 chars
    chunks = chunk_markdown(big_para, chunk_tokens=50, overlap_tokens=10)
    assert len(chunks) > 1
    # All content should be preserved (allowing overlap)
    combined = " ".join(c.text for c in chunks)
    assert "word" in combined


def test_preamble_before_heading():
    """Content before the first heading is captured."""
    text = "Intro text.\n\n# First Heading\n\nHeading content."
    chunks = chunk_markdown(text)
    assert any(c.heading == "" and "Intro" in c.text for c in chunks)
    assert any(c.heading == "# First Heading" for c in chunks)


def test_empty_content():
    """Empty or whitespace-only content produces no chunks."""
    assert chunk_markdown("") == []
    assert chunk_markdown("   \n\n  ") == []


def test_paragraph_packing():
    """Multiple small paragraphs under one heading pack into a single chunk."""
    text = "# Title\n\nA.\n\nB.\n\nC.\n\nD."
    chunks = chunk_markdown(text, chunk_tokens=200)
    # All 4 tiny paragraphs should fit in one chunk
    assert len(chunks) == 1
    assert "A." in chunks[0].text
    assert "D." in chunks[0].text
