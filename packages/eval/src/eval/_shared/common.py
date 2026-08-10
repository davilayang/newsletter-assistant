"""Shared benchmark helpers — infra reused across suites (extraction, verifier)."""

import sqlite3

from pathlib import Path
from typing import Any, TypeVar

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


def to_responses_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Chat-Completions-shaped messages to a Responses API `input` list.

    Eval fixtures are authored in the Chat Completions shape (system / user /
    assistant-with-tool_calls / tool). The Responses API takes a flat item list
    instead: the system prompt travels as the top-level `instructions`
    parameter and is dropped here, assistant `tool_calls` become
    `function_call` items, and `tool` rows become `function_call_output` items
    matched back by `call_id`. An assistant turn carrying only tool calls emits
    no message item, since the API rejects empty content.
    """
    items: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "assistant" and m.get("tool_calls"):
            for tc in m["tool_calls"]:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": tc["id"],
                        "name": tc["function"]["name"],
                        "arguments": tc["function"]["arguments"],
                    }
                )
            if m.get("content"):
                items.append({"role": "assistant", "content": m["content"]})
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": m.get("tool_call_id", ""),
                    "output": m.get("content", ""),
                }
            )
        elif m.get("content"):
            items.append({"role": role, "content": m["content"]})
    return items


def to_responses_tools(chat_schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert Chat Completions tool schemas to the Responses API's flatter
    shape — the function's name/description/parameters sit at the top level of
    the tool object rather than nested under a `function` key."""
    return [
        {
            "type": "function",
            "name": s["function"]["name"],
            "description": s["function"].get("description", ""),
            "parameters": s["function"]["parameters"],
        }
        for s in chat_schemas
    ]
