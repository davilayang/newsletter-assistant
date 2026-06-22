"""TDD: update_brief_status MCP tool — write-back loop for briefs."""

from pathlib import Path

import pytest

from core import briefs
from mcp_server import tools


def _seed_brief(briefs_dir: Path) -> briefs.BriefRow:
    return briefs.save_brief(
        title="Test brief",
        question="What about X?",
        body="Body content",
        content_ids=["c1"],
        briefs_dir=briefs_dir,
    )


def test_update_brief_status_flips_status_and_returns_row(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(briefs_dir)
    assert row.status == "drafted"

    out = tools.update_brief_status(
        brief_id=row.brief_id,
        status="done",
        briefs_dir=briefs_dir,
    )

    assert out["brief_id"] == row.brief_id
    assert out["status"] == "done"

    on_disk = briefs.read_brief(row.brief_id, briefs_dir=briefs_dir)
    assert on_disk is not None
    assert on_disk.status == "done"


def test_update_brief_status_unknown_brief_raises(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    briefs_dir.mkdir()
    with pytest.raises(LookupError):
        tools.update_brief_status(
            brief_id="018f0000-0000-7000-0000-000000000000",
            status="done",
            briefs_dir=briefs_dir,
        )


def test_update_brief_status_invalid_status_raises(tmp_path: Path):
    briefs_dir = tmp_path / "briefs"
    row = _seed_brief(briefs_dir)
    with pytest.raises(ValueError):
        tools.update_brief_status(
            brief_id=row.brief_id,
            status="bogus",
            briefs_dir=briefs_dir,
        )
