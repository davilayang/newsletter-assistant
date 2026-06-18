# tests/knowledge/test_briefs_views.py
"""Schema views — v_brief_summary / v_voice_eval_open_findings / v_stale_runs."""


from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from knowledge.briefs import (
    _connect,
    record_brief_run_event,
    register_artifact,
    save_brief,
    start_brief_run,
    upsert_voice_eval_finding,
)


def _seed_brief(db: Path) -> str:
    bid = str(uuid4())
    save_brief(
        brief_id=bid,
        title="seed",
        slug=f"seed-{bid[:8]}",
        body="body",
        question="q?",
        content_ids=["c1"],
        db_path=db,
    )
    return bid


def test_v_brief_summary_counts_artifacts_and_events(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, db_path=db)
    record_brief_run_event(run_id, event_type="brief_loaded", db_path=db)
    record_brief_run_event(run_id, event_type="raw_loaded", db_path=db)
    register_artifact(
        brief_id=bid,
        kind="note",
        payload={"a": 1},
        uri="note://a",
        summary="s",
        db_path=db,
    )

    with _connect(db) as conn:
        row = conn.execute(
            "SELECT * FROM v_brief_summary WHERE brief_id = ?", (bid,)
        ).fetchone()
    assert row["artifact_count"] == 1
    assert row["event_count"] == 2
    assert row["status"] == "published"


def test_v_brief_summary_days_to_execute_null_when_unfinished(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    with _connect(db) as conn:
        row = conn.execute(
            "SELECT days_to_execute FROM v_brief_summary WHERE brief_id = ?",
            (bid,),
        ).fetchone()
    assert row["days_to_execute"] is None


def test_v_voice_eval_open_findings_excludes_actioned(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    fid_open = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="missed_main_tension",
        severity="high",
        sample_content_ids=["c1"],
        db_path=db,
    )
    fid_actioned = upsert_voice_eval_finding(
        extraction_prompt_label="topic_card_v1",
        failure_mode="wrong_concept",
        severity="med",
        sample_content_ids=["c2"],
        db_path=db,
    )
    with _connect(db) as conn:
        conn.execute(
            "UPDATE voice_eval_findings SET status = 'actioned' "
            "WHERE finding_id = ?",
            (fid_actioned,),
        )
        rows = conn.execute(
            "SELECT finding_id FROM v_voice_eval_open_findings"
        ).fetchall()
    ids = {r["finding_id"] for r in rows}
    assert fid_open in ids
    assert fid_actioned not in ids


def test_v_stale_runs_surfaces_in_progress_with_old_last_event(
    tmp_path: Path,
) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    fresh_run = start_brief_run(bid, db_path=db)
    record_brief_run_event(fresh_run, event_type="brief_loaded", db_path=db)
    stale_run = start_brief_run(bid, db_path=db)
    record_brief_run_event(stale_run, event_type="brief_loaded", db_path=db)
    long_ago = (datetime.now(tz=timezone.utc) - timedelta(hours=6)).isoformat()
    with _connect(db) as conn:
        conn.execute(
            "UPDATE brief_runs SET last_event_at = ? WHERE run_id = ?",
            (long_ago, stale_run),
        )
        rows = conn.execute("SELECT run_id FROM v_stale_runs").fetchall()
    ids = {r["run_id"] for r in rows}
    assert stale_run in ids
    assert fresh_run not in ids
