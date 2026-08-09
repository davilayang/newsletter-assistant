"""Shared benchmark helpers — infra reused across suites (extraction, verifier)."""

import sqlite3

from pathlib import Path
from typing import TypeVar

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
