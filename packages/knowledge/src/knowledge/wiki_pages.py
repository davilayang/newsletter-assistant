# src/knowledge/wiki_pages.py
# Read-only adapter over kp's synthesized entity wiki (rendered .md pages +
# _index/resolve.json) on the RO /kp-data bind mount. NA vector-searches the
# wiki summary (vector_store.search_wiki) then fetches the page here for body
# highlights + related tie-backs. Reads resolve.json + .md ONLY, never wiki.db.
#
# Frontmatter contract mirrors kp domains/wiki/io.py (entity_id, title,
# entity_type, summary, aliases, related[entity_ids], sources[refs],
# num_sources, updated_at) + free-prose body. Degrades to None on any
# missing/old-format/pruned input — recall's episodic lanes always answer.

import json

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core.config import settings

# resolve.json schema_version this adapter understands. Bump when kp changes the
# resolve.json shape (kp wiki_index.py _SCHEMA_VERSION).
SUPPORTED_SCHEMA = {1}

_FRONTMATTER_DELIMITER = "---"


@dataclass
class WikiPage:
    entity_id: str
    title: str
    entity_type: str
    summary: str
    num_sources: int
    highlights: list[str] = field(default_factory=list)  # body "- " bullet lines
    related: list[str] = field(default_factory=list)  # resolved related titles
    sources: list[str] = field(default_factory=list)  # source-refs
    stale: bool = False  # page_hash mismatch vs the search hit (FM2)


def _wiki_dir() -> Path | None:
    """Seam: the wiki dir, or None when SIBLING_DATA_DIR is unset. Monkeypatched
    in tests."""
    return settings.wiki_dir


def _load_resolve() -> dict | None:
    """Parse `_index/resolve.json`, or None if absent/unreadable/unsupported.

    Never raises — a missing dir (SIBLING_DATA_DIR unset), a pre-bridge kp
    checkout (only aliases.json, no resolve.json), a parse error, or an
    unsupported schema_version all degrade to None so recall falls back to the
    episodic lanes."""
    wiki = _wiki_dir()
    if wiki is None:
        return None
    path = wiki / "_index" / "resolve.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema_version") not in SUPPORTED_SCHEMA:
        return None
    return data


def fetch_entity(
    entity_id: str, expected_page_hash: str | None = None
) -> WikiPage | None:
    """Load one wiki page by entity_id, or None if it can't be resolved.

    Returns None (never raises) when: resolve.json is unavailable (FM3), the
    entity_id isn't in resolve — pruned below the page-worthiness floor (FM1),
    or the rendered file is missing on disk (FM1 re-slug/prune). If
    `expected_page_hash` (the hash the vector was indexed at) differs from the
    resolve page_hash (the page was re-rendered since indexing), the page is
    still returned with `stale=True` (FM2)."""
    resolve = _load_resolve()
    if resolve is None:
        return None
    entities = resolve.get("entities", {})
    ent = entities.get(entity_id)
    if ent is None:
        return None  # FM1: pruned / unknown id
    wiki = _wiki_dir()
    assert wiki is not None  # resolve loaded => wiki dir exists
    path = wiki / ent["file"]
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None  # FM1: resolve points at a file no longer on disk
    meta, body = _split_frontmatter(text)

    related_titles = [
        entities[rid]["name"] for rid in meta.get("related", []) if rid in entities
    ]
    stale = expected_page_hash is not None and expected_page_hash != ent.get(
        "page_hash"
    )
    return WikiPage(
        entity_id=str(meta.get("entity_id", entity_id)),
        title=str(meta.get("title", ent.get("name", ""))),
        entity_type=str(meta.get("entity_type", ent.get("type", ""))),
        summary=str(meta.get("summary", "")),
        num_sources=int(ent.get("num_sources", meta.get("num_sources", 0))),
        highlights=_body_bullets(body),
        related=related_titles,
        sources=list(meta.get("sources", [])),
        stale=stale,
    )


def _body_bullets(body: str) -> list[str]:
    """The `- ` bullet lines from the prose body — where specifics (numbers,
    benchmarks) live. Bold `**Label:**` markers are stripped so the line reads
    aloud cleanly."""
    out: list[str] = []
    for line in body.splitlines():
        s = line.strip()
        if s.startswith("- "):
            out.append(s[2:].replace("**", "").strip())
    return out


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Split `---`-delimited YAML frontmatter from the markdown body. Mirrors
    kp domains/wiki/io.py so NA parses pages the same way the producer writes
    them."""
    text = text.strip()
    if not text.startswith(_FRONTMATTER_DELIMITER):
        return {}, text
    rest = text[len(_FRONTMATTER_DELIMITER) :]
    end = rest.find(f"\n{_FRONTMATTER_DELIMITER}")
    if end == -1:
        return {}, text
    meta = yaml.safe_load(rest[:end])
    body = rest[end + len(f"\n{_FRONTMATTER_DELIMITER}") :].lstrip("\n")
    return (meta if isinstance(meta, dict) else {}), body
