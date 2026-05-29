# tests/eval/test_replay_faithfulness.py
# Snapshot CI test: replay's build_messages produces byte-equal output to
# a committed expected_messages.yaml for fixture scenarios.
#
# What this catches:
#   1. core.prompts.composers / core.prompts.assembly output changes
#      without updating fixture expectations → snapshot fails red.
#   2. New injection added in production whose canonical replay walk
#      diverges → expected output drifts.
#   3. Drift between production store-API signatures and the materialiser
#      (codex finding #2) — the materialiser is the SAME path production
#      writes through, so a column rename / signature change breaks here
#      before the byte-comparison runs.
#   4. SessionReplay column-rename drift on the read side — materialiser
#      writes, replay reads; any schema rename breaks one of the two.
#
# What this does NOT catch:
#   - Production hot-path execution (sub-agent extraction, LiveKit wiring).
#   - Side-effect ordering (lens_log, tracing buffers).
#   - Race-resolved Policy slot position in production (canonical replay
#     ordering ≠ literal production order, by design per codex finding #1).

from pathlib import Path

import pytest
import yaml

from eval.replay.runner import build_messages
from eval.replay.session import SessionReplay

from .fixtures.replay._materialise import materialise_fixture

FIXTURES_ROOT = Path(__file__).parent / "fixtures" / "replay"

SCENARIO_TO_SESSION_ID = {
    "happy_path": "fixture-happy-path",
}


@pytest.mark.parametrize("scenario", ["happy_path"])
def test_assemble_full_context_byte_equal_expected(
    tmp_path: Path, scenario: str
) -> None:
    fixture_dir = FIXTURES_ROOT / scenario
    sessions_db = tmp_path / "sessions.db"
    raw_store_db = tmp_path / "raw_store.db"

    materialise_fixture(fixture_dir, sessions_db, raw_store_db)

    replay = SessionReplay(
        SCENARIO_TO_SESSION_ID[scenario],
        sessions_db_path=sessions_db,
        raw_store_db_path=raw_store_db,
    )
    session_ctx = replay.session_context()
    target_idx = int((fixture_dir / "target_turn_index.txt").read_text().strip())
    turns = replay.turns(limit=target_idx + 1)
    prompt_body = (fixture_dir / "prompt_body.txt").read_text()

    actual = build_messages(
        prompt_body,
        turns,
        target_idx,
        session_context=session_ctx,
    )

    expected_path = fixture_dir / "expected_messages.yaml"
    expected = yaml.safe_load(expected_path.read_text())
    assert actual == expected, (
        f"\nReplay output diverged from {expected_path.name}.\n"
        f"If the change is intentional, regenerate the fixture:\n"
        f"  uv run python -m tests.eval.fixtures.replay._regen {scenario}\n"
        f"and code-review the diff before committing."
    )


def test_session_replay_walks_materialised_db() -> None:
    """Schema-compat smoke: walking the materialised DB end-to-end without error.

    Replaces the separate frozen-snapshot smoke test the plan proposed —
    the materialised fixture exercises the same read paths and catches
    column-rename drift without committing binary .db files.
    """
    import tempfile

    fixture_dir = FIXTURES_ROOT / "happy_path"
    with tempfile.TemporaryDirectory() as tmp:
        sessions_db = Path(tmp) / "sessions.db"
        raw_store_db = Path(tmp) / "raw_store.db"
        materialise_fixture(fixture_dir, sessions_db, raw_store_db)

        replay = SessionReplay(
            "fixture-happy-path",
            sessions_db_path=sessions_db,
            raw_store_db_path=raw_store_db,
        )
        meta = replay.metadata()
        assert meta.session_id == "fixture-happy-path"

        ctx = replay.session_context()
        assert ctx.timestamp_message
        assert ctx.summaries_message is not None  # one prior session seeded

        turns = replay.turns()
        assert len(turns) > 0
        assert turns[0].topic_card  # Topic Card hydrates
        assert turns[0].profile_card  # Profile Card hydrates
