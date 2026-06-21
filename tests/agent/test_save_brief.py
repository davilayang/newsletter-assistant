"""Tests for the save_brief voice-agent function-tool wiring (Task #35)."""

import asyncio

from pathlib import Path


def test_save_brief_tool_persists_brief_and_returns_confirmation(
    tmp_path: Path, monkeypatch
) -> None:
    """save_brief tool writes a brief to disk and returns a confirmation string."""
    import core.briefs as briefs_module

    monkeypatch.setattr(briefs_module, "BRIEFS_DIR", tmp_path)

    from agent.tools import save_brief

    result = asyncio.run(
        save_brief(
            None,
            title="When to delegate retrieval to the wiki layer",
            question=(
                "Should retrieval over recurring entities go through the wiki "
                "summary rather than chunk vectors?"
            ),
            body=(
                "Investigate whether wiki-page-level retrieval outperforms "
                "chunk vectors for repeated entity queries — start with the "
                "wiki synthesis design notes."
            ),
            content_ids=["medium:abc123"],
            opening_moves=["Read wiki synthesis design notes"],
        )
    )

    assert "saved" in result.lower()
    files = list(tmp_path.glob("*.md"))
    assert len(files) == 1, f"expected one brief file, got {files}"
