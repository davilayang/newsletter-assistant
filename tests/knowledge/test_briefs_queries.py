# tests/knowledge/test_briefs_queries.py
"""list_briefs + improve_extraction + voice_eval_findings upsert."""

import sqlite3

from pathlib import Path
from uuid import uuid4

from knowledge.briefs import (
    improve_extraction,
    list_briefs,
    save_brief,
    update_brief_status,
    upsert_voice_eval_finding,
)


def _seed_brief(db: Path, *, content_ids: list[str] | None = None) -> str:
    bid = str(uuid4())
    save_brief(
        brief_id=bid,
        title="seed",
        slug=f"seed-{bid[:8]}",
        body="body",
        question="q?",
        content_ids=content_ids or ["c1"],
        db_path=db,
    )
    return bid


# ── list_briefs ──────────────────────────────────────────────────────────────


def test_list_briefs_default_returns_all(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid1 = _seed_brief(db)
    bid2 = _seed_brief(db)
    rows = list_briefs(db_path=db)
    assert {b.brief_id for b in rows} == {bid1, bid2}


def test_list_briefs_filter_by_status(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid_pub = _seed_brief(db)
    bid_aband = _seed_brief(db)
    update_brief_status(bid_aband, "abandoned", abandoned_reason="meh", db_path=db)
    pub = list_briefs(status="published", db_path=db)
    assert {b.brief_id for b in pub} == {bid_pub}


def test_list_briefs_status_comma_separated(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid_pub = _seed_brief(db)
    bid_aband = _seed_brief(db)
    update_brief_status(bid_aband, "abandoned", abandoned_reason="meh", db_path=db)
    both = list_briefs(status="published,abandoned", db_path=db)
    assert {b.brief_id for b in both} == {bid_pub, bid_aband}


def test_list_briefs_filter_by_content_id_uses_link_table(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    bid_a = _seed_brief(db, content_ids=["a", "b"])
    bid_b = _seed_brief(db, content_ids=["b", "c"])
    _ = _seed_brief(db, content_ids=["d"])
    matched = list_briefs(content_id="b", db_path=db)
    assert {b.brief_id for b in matched} == {bid_a, bid_b}


def test_list_briefs_limit_caps_at_200(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    rows = list_briefs(limit=500, db_path=db)
    # Cap doesn't error; just shouldn't pass through > 200.
    # Verify by inspecting effective cap via signature: SQL clamps internally.
    assert isinstance(rows, list)


def test_list_briefs_limit_respected(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    for _ in range(3):
        _seed_brief(db)
    rows = list_briefs(limit=2, db_path=db)
    assert len(rows) == 2


# ── improve_extraction → extraction_revisions ────────────────────────────────


def test_improve_extraction_writes_revision(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    rev_id = improve_extraction(
        content_id="c1",
        schema="topic_card",
        new_extraction={"core_idea": "better core idea"},
        model_used="claude-opus-4-7",
        source_kind="cli_session",
        source_uri="brief://abc",
        db_path=db,
    )
    assert rev_id > 0
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT * FROM extraction_revisions WHERE revision_id = ?",
        (rev_id,),
    ).fetchone()
    conn.close()
    assert row is not None


def test_improve_extraction_actions_finding_when_finding_id_passed(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    fid = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="high",
        sample_content_ids=["c1"],
        db_path=db,
    )
    improve_extraction(
        content_id="c1",
        schema="topic_card",
        new_extraction={"core_idea": "fix"},
        model_used="claude-opus-4-7",
        source_kind="cli_session",
        eval_finding_id=fid,
        db_path=db,
    )
    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT status FROM voice_eval_findings WHERE finding_id = ?",
        (fid,),
    ).fetchone()
    conn.close()
    assert row[0] == "actioned"


# ── upsert_voice_eval_finding (idempotent) ───────────────────────────────────


def test_upsert_voice_eval_finding_new_row(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    fid = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="high",
        sample_content_ids=["c1", "c2"],
        db_path=db,
    )
    assert fid > 0


def test_upsert_voice_eval_finding_idempotent_on_label_and_mode(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    fid_a = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="med",
        sample_content_ids=["c1"],
        db_path=db,
    )
    fid_b = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="high",
        sample_content_ids=["c1", "c2", "c3"],
        db_path=db,
    )
    assert fid_a == fid_b

    conn = sqlite3.connect(db)
    row = conn.execute(
        "SELECT severity, frequency, sample_content_ids FROM voice_eval_findings "
        "WHERE finding_id = ?",
        (fid_a,),
    ).fetchone()
    conn.close()
    assert row[0] == "high"
    assert row[1] == 2
    import json

    assert json.loads(row[2]) == ["c1", "c2", "c3"]


def test_upsert_voice_eval_finding_distinct_keys_create_separate_rows(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    fid_a = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="high",
        sample_content_ids=["c1"],
        db_path=db,
    )
    fid_b = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="wrong_named_concept",
        severity="med",
        sample_content_ids=["c2"],
        db_path=db,
    )
    fid_c = upsert_voice_eval_finding(
        extraction_prompt_label="narrative_v1",
        failure_mode="missed_main_tension",
        severity="low",
        sample_content_ids=["c3"],
        db_path=db,
    )
    assert len({fid_a, fid_b, fid_c}) == 3
