# tests/knowledge/test_briefs_artifacts.py
"""register_artifact — operational kind payload validation + terminal guard."""

from pathlib import Path
from uuid import uuid4

import pytest

from knowledge.briefs import (
    get_brief_artifacts,
    register_artifact,
    save_brief,
    start_brief_run,
    update_brief_status,
)
from knowledge.briefs.artifacts import (
    ArtifactPayloadError,
    validate_artifact_payload,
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


# ── validate_artifact_payload (pure) ─────────────────────────────────────────


class TestValidatePrKind:
    def test_happy(self) -> None:
        validate_artifact_payload(
            "pr",
            {"url": "https://github.com/x/y/pull/1", "branch": "feat/x", "repo": "x/y"},
        )

    def test_missing_url_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="url"):
            validate_artifact_payload("pr", {"branch": "feat/x", "repo": "x/y"})

    def test_wrong_type_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="url"):
            validate_artifact_payload(
                "pr", {"url": 123, "branch": "feat/x", "repo": "x/y"}
            )

    def test_optional_merge_commit_sha_accepted(self) -> None:
        validate_artifact_payload(
            "pr",
            {
                "url": "https://github.com/x/y/pull/1",
                "branch": "feat/x",
                "repo": "x/y",
                "additions": 100,
                "deletions": 50,
                "merged_at": "2026-06-18T10:00:00Z",
                "merge_commit_sha": "abc123",
            },
        )


class TestValidateFindingKind:
    def test_happy(self) -> None:
        validate_artifact_payload(
            "finding",
            {
                "path": "src/x.py",
                "category": "perf",
                "summary": "slow loop",
                "severity": "med",
            },
        )

    def test_missing_severity_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="severity"):
            validate_artifact_payload(
                "finding",
                {"path": "src/x.py", "category": "perf", "summary": "slow"},
            )

    def test_invalid_severity_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="severity"):
            validate_artifact_payload(
                "finding",
                {
                    "path": "src/x.py",
                    "category": "perf",
                    "summary": "slow",
                    "severity": "critical",
                },
            )

    def test_evidence_uri_optional(self) -> None:
        validate_artifact_payload(
            "finding",
            {
                "path": "src/x.py",
                "category": "perf",
                "summary": "slow",
                "severity": "high",
                "evidence_uri": "session://transcript/abc",
            },
        )


class TestValidateChildBriefKind:
    def test_happy(self) -> None:
        validate_artifact_payload(
            "child_brief",
            {"child_brief_id": "uuid-123", "relationship": "spawned-from"},
        )

    def test_invalid_relationship_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="relationship"):
            validate_artifact_payload(
                "child_brief",
                {"child_brief_id": "uuid", "relationship": "sibling"},
            )


class TestValidateVoiceEvalKind:
    def test_happy_accurate(self) -> None:
        validate_artifact_payload(
            "voice_eval",
            {
                "content_id": "c1",
                "extraction_prompt_label": "topic_card_v1",
                "verdict": "accurate",
                "failure_modes": [],
                "severity": "low",
            },
        )

    def test_inaccurate_empty_failure_modes_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="failure_modes"):
            validate_artifact_payload(
                "voice_eval",
                {
                    "content_id": "c1",
                    "extraction_prompt_label": "topic_card_v1",
                    "verdict": "inaccurate",
                    "failure_modes": [],
                    "severity": "high",
                },
            )

    def test_partial_with_failure_modes_ok(self) -> None:
        validate_artifact_payload(
            "voice_eval",
            {
                "content_id": "c1",
                "extraction_prompt_label": "topic_card_v1",
                "verdict": "partial",
                "failure_modes": ["missed_main_tension"],
                "severity": "med",
            },
        )

    def test_invalid_verdict_raises(self) -> None:
        with pytest.raises(ArtifactPayloadError, match="verdict"):
            validate_artifact_payload(
                "voice_eval",
                {
                    "content_id": "c1",
                    "extraction_prompt_label": "topic_card_v1",
                    "verdict": "wrong",
                    "failure_modes": [],
                    "severity": "low",
                },
            )


class TestValidateDecorativeKind:
    @pytest.mark.parametrize("kind", ["note", "sketch", "draft", "arbitrary_kind"])
    def test_accepts_open_dict(self, kind: str) -> None:
        validate_artifact_payload(kind, {"anything": "goes"})
        validate_artifact_payload(kind, {})


# ── register_artifact (CRUD) ─────────────────────────────────────────────────


def test_register_artifact_pr_round_trip(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    run_id = start_brief_run(bid, db_path=db)
    aid = register_artifact(
        brief_id=bid,
        run_id=run_id,
        kind="pr",
        payload={
            "url": "https://github.com/x/y/pull/1",
            "branch": "feat/x",
            "repo": "x/y",
        },
        uri="https://github.com/x/y/pull/1",
        summary="ships the thing",
        db_path=db,
    )
    arts = get_brief_artifacts(bid, db_path=db)
    assert len(arts) == 1
    assert arts[0]["artifact_id"] == aid
    assert arts[0]["kind"] == "pr"
    assert arts[0]["payload"]["url"] == "https://github.com/x/y/pull/1"
    assert arts[0]["uri"] == "https://github.com/x/y/pull/1"
    assert arts[0]["run_id"] == run_id


def test_register_artifact_pr_missing_url_rejects(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    with pytest.raises(ArtifactPayloadError):
        register_artifact(
            brief_id=bid,
            kind="pr",
            payload={"branch": "feat/x", "repo": "x/y"},
            uri="uri",
            summary="s",
            db_path=db,
        )


def test_register_artifact_decorative_open_dict(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    register_artifact(
        brief_id=bid,
        kind="note",
        payload={"freeform": "anything"},
        uri="note://x",
        summary="s",
        db_path=db,
    )
    arts = get_brief_artifacts(bid, db_path=db)
    assert arts[0]["payload"] == {"freeform": "anything"}


def test_register_artifact_terminal_state_rejects(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    update_brief_status(bid, "executed", run_summary="done", db_path=db)
    with pytest.raises(ValueError, match="terminal"):
        register_artifact(
            brief_id=bid,
            kind="note",
            payload={"x": 1},
            uri="note://x",
            summary="s",
            db_path=db,
        )


def test_register_artifact_terminal_state_force_overrides(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    update_brief_status(bid, "claimed", claimed_by="laptop-A", db_path=db)
    update_brief_status(bid, "executed", run_summary="done", db_path=db)
    register_artifact(
        brief_id=bid,
        kind="note",
        payload={"corrective": True},
        uri="note://x",
        summary="s",
        force=True,
        db_path=db,
    )
    arts = get_brief_artifacts(bid, db_path=db)
    assert len(arts) == 1


def test_register_artifact_unknown_brief_raises(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    with pytest.raises(LookupError):
        register_artifact(
            brief_id=str(uuid4()),
            kind="note",
            payload={},
            uri="x",
            summary="s",
            db_path=db,
        )


def test_get_brief_artifacts_filter_by_kind(tmp_path: Path) -> None:
    db = tmp_path / "briefs.db"
    bid = _seed_brief(db)
    register_artifact(
        brief_id=bid,
        kind="note",
        payload={"a": 1},
        uri="note://a",
        summary="s",
        db_path=db,
    )
    register_artifact(
        brief_id=bid,
        kind="note",
        payload={"a": 2},
        uri="note://b",
        summary="s",
        db_path=db,
    )
    register_artifact(
        brief_id=bid,
        kind="finding",
        payload={
            "path": "p",
            "category": "c",
            "summary": "s",
            "severity": "low",
        },
        uri="finding://x",
        summary="s",
        db_path=db,
    )
    assert len(get_brief_artifacts(bid, kind="note", db_path=db)) == 2
    assert len(get_brief_artifacts(bid, kind="finding", db_path=db)) == 1
    assert len(get_brief_artifacts(bid, db_path=db)) == 3
