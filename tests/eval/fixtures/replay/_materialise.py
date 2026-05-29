# tests/eval/fixtures/replay/_materialise.py
# Seeds two fresh SQLite DBs from a YAML fixture via production store APIs.
#
# Verify-before-implementing gate (codex finding #2): every write goes
# through the same writers production uses, so a future signature change
# in session_store.append_*, user_store.apply_profile_diff, or
# store.apply_topic_diff breaks this materialiser at import/call time —
# the snapshot test fails red before byte-comparison, surfacing drift
# loudly rather than silently.
#
# Verified signatures at 2026-05-29 (grep output):
#   session_store.create_session(session_id, *, prompt_n_docstrings_hash=None,
#                                model_config_hash=None,
#                                main_agent_prompt_label=None, db_path=None)
#   session_store.end_session(session_id, summary=None, db_path=None)
#   session_store.append_turn(session_id, role, content, db_path=None)
#   session_store.append_policy_log(session_id, *, turn_index, intent,
#                                   opening_angle, hook_anchor, next_move_type,
#                                   topic_content_id, profile_attr_count,
#                                   topic_prompt_label=None, db_path=None)
#   user_store.apply_profile_diff(new_card, *, source_fact_ids,
#                                 generator_version, user_subject='user',
#                                 db_path=None)
#   store.apply_topic_diff(content_id, new_card, *, generator_version,
#                          db_path=DB_PATH)
#
# `started_at` backdating uses a raw-SQL UPDATE — no public writer exists
# for that, and the fixture needs deterministic timestamps. Documented
# exception (plan §"Open at implementation time").

import sqlite3

from pathlib import Path

import yaml

from knowledge import session_store, store, user_store


def materialise_fixture(
    fixture_dir: Path, sessions_db: Path, raw_store_db: Path
) -> None:
    """Seed sessions_db + raw_store_db from YAML files in fixture_dir."""
    session_meta = yaml.safe_load((fixture_dir / "session.yaml").read_text())
    prior_sessions = (
        yaml.safe_load((fixture_dir / "prior_sessions.yaml").read_text()) or []
    )
    turns = yaml.safe_load((fixture_dir / "turns.yaml").read_text()) or []
    policy_log = yaml.safe_load((fixture_dir / "policy_log.yaml").read_text()) or []
    profile_card = yaml.safe_load((fixture_dir / "profile_card.yaml").read_text()) or {}
    topic_cards = yaml.safe_load((fixture_dir / "topic_cards.yaml").read_text()) or []

    for prior in prior_sessions:
        session_store.create_session(
            prior["session_id"],
            db_path=sessions_db,
        )
        session_store.end_session(
            prior["session_id"],
            summary=prior["summary"],
            db_path=sessions_db,
        )
        _backdate_started_at(sessions_db, prior["session_id"], prior["started_at"])

    session_store.create_session(
        session_meta["session_id"],
        main_agent_prompt_label=session_meta.get("main_agent_prompt_label"),
        db_path=sessions_db,
    )
    _backdate_started_at(
        sessions_db,
        session_meta["session_id"],
        session_meta["started_at"],
    )
    if session_meta.get("summary"):
        session_store.end_session(
            session_meta["session_id"],
            summary=session_meta["summary"],
            db_path=sessions_db,
        )

    for turn in turns:
        session_store.append_turn(
            session_meta["session_id"],
            turn["role"],
            turn["content"],
            db_path=sessions_db,
        )

    for entry in policy_log:
        session_store.append_policy_log(
            session_meta["session_id"],
            turn_index=entry["turn_index"],
            intent=entry["intent"],
            opening_angle=entry["opening_angle"],
            hook_anchor=entry.get("hook_anchor"),
            next_move_type=entry["next_move_type"],
            topic_content_id=entry.get("topic_content_id"),
            profile_attr_count=entry.get("profile_attr_count", 0),
            topic_prompt_label=entry.get("topic_prompt_label"),
            db_path=sessions_db,
        )

    if profile_card:
        user_store.apply_profile_diff(
            profile_card,
            source_fact_ids=[],
            generator_version="fixture",
            db_path=sessions_db,
        )
        # apply_profile_diff stamps valid_from = now(), but replay reads
        # the SCD-2 snapshot "as of" the session's started_at — a fixture
        # backdated to 2026 wouldn't include rows inserted now. Backdate
        # valid_from so the historic-as-of filter picks the seeded card up.
        _backdate_profile_attrs_valid_from(sessions_db)

    for entry in topic_cards:
        store.apply_topic_diff(
            entry["content_id"],
            entry["card"],
            generator_version=entry.get("generator_version", "v5"),
            db_path=raw_store_db,
        )


def _backdate_profile_attrs_valid_from(sessions_db: Path) -> None:
    """Force every currently-valid profile_attrs row to be visible to any
    historic SCD-2 read. Replay's `profile_card_at` filters
    `valid_from <= when AND (valid_to IS NULL OR valid_to > when)` — without
    backdating, fixture rows inserted now (valid_from = today's UTC) are
    invisible to a session backdated to e.g. 2026-05-29.
    """
    with sqlite3.connect(sessions_db) as con:
        con.execute(
            "UPDATE profile_attrs SET valid_from = '1970-01-01T00:00:00+00:00' "
            "WHERE valid_to IS NULL",
        )


def _backdate_started_at(sessions_db: Path, session_id: str, started_at: str) -> None:
    """Force a session's `started_at` to a fixture-supplied ISO string.

    No public writer exists for this — `create_session` stamps `started_at`
    to `now()`. Replay correctness depends on `started_at` matching the
    fixture so the session-rejoin filter (`started_at < this_session`)
    picks the right priors and the timestamp message renders deterministically.
    """
    with sqlite3.connect(sessions_db) as con:
        con.execute(
            "UPDATE sessions SET started_at = ? WHERE session_id = ?",
            (started_at, session_id),
        )
