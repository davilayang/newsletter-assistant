"""Shared benchmark helpers — infra reused across suites (extraction, verifier)."""

import os
import sqlite3

from pathlib import Path
from typing import TypeVar

import pytest
import yaml

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def load_source(content_id: str, db_path: Path) -> tuple[str, str]:
    """Returns (content_md, source_key). Opens corpus.db read-only."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT content_md, source_key FROM contents WHERE content_id = ?",
            (content_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise KeyError(f"content_id not in corpus: {content_id}")
    content_md, source_key = row
    if not content_md or not content_md.strip():
        raise ValueError(f"empty content_md for {content_id}")
    return content_md, source_key


def load_golden(path: Path, model: type[T]) -> list[T]:
    """Parse a golden fixture YAML (`items:` list) into a list of pydantic models."""
    raw = yaml.safe_load(path.read_text())
    return [model(**it) for it in raw["items"]]


# Models emit typographic punctuation ("That’s all", "he said “X”") where
# fixtures are written with ASCII. A byte-exact substring match therefore
# never fires on an apostrophe-bearing phrase — it silently fails probes
# whose response was correct, and silently lets forbidden phrases through.
# Fold both haystack and needle before comparing.
_PUNCT_FOLD = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})


def fold_for_match(text: str) -> str:
    """Lowercase *text* and normalise typographic quotes to ASCII."""
    return (text or "").translate(_PUNCT_FOLD).lower()


def require_eval_config(gate: str) -> None:
    """Abort a credential-less merge-gate run instead of letting it skip to green.

    `EVAL_MODEL` + `EVAL_API_KEY` (from `.env.eval`) are what lets a gate reach a
    model; without them every case skips, which pytest reports as a pass. The poe
    tasks that run a gate on purpose set `EVAL_GATE_REQUIRED=1`, so a missing
    credential there is a hard error; anywhere else (a plain `poe test` sweeping
    the module up) it stays a skip.
    """
    missing = [v for v in ("EVAL_MODEL", "EVAL_API_KEY") if not os.getenv(v)]
    if not missing:
        return
    reason = f"{' + '.join(missing)} not set (configure in .env.eval)"
    if os.getenv("EVAL_GATE_REQUIRED"):
        raise RuntimeError(
            f"{gate} gate was requested but cannot run: {reason}. "
            f"A skipped gate is not a passing gate."
        )
    pytest.skip(reason, allow_module_level=True)
