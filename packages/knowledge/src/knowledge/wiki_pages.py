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
import logging

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from core.config import settings

logger = logging.getLogger(__name__)

# resolve.json schema_versions this adapter understands (kp wiki_index.py
# _SCHEMA_VERSION). ADD to this set when kp bumps; never narrow it, because
# `_load_resolve` rejects an unlisted version by returning None for the whole
# file — wiki recall goes dark with no error and no log. Keeping old versions
# listed costs nothing and means a kp rollback stays readable.
#
# 2 is accepted BEFORE kp emits it, which trades one silent failure for a
# quieter one: an unlisted version blacks recall out entirely (loud in effect,
# if not in logs), whereas an accepted-but-unexpected shape can be misread
# field by field. Only one field is a guess — the user-claims flag below — and
# it logs when it cannot find either spelling, so the guess announces itself
# instead of degrading to a plausible False.
SUPPORTED_SCHEMA = {1, 2}

# The resolve-entry key carrying "this page includes promoted user claims".
# v1 spells it `has_derived`. kp's v2 is EXPECTED to spell it `has_user_claims`
# — expected, not confirmed: at the time of writing kp is still on schema 1 and
# the string appears nowhere in that repo. Both are read, newest first.
_USER_CLAIMS_KEYS = ("has_user_claims", "has_derived")

_FRONTMATTER_DELIMITER = "---"


@dataclass
class WikiPage:
    entity_id: str
    title: str
    entity_type: str
    summary: str  # the vetted one-line distillation — the recall hook
    num_sources: int
    related: list[str] = field(default_factory=list)  # resolved related titles
    sources: list[str] = field(default_factory=list)  # source-refs
    stale: bool = False  # page_hash mismatch vs the search hit (FM2)
    has_derived: bool = False  # page carries `derived` claims (promoted notes)
    body: str = ""  # free-prose body after the frontmatter block
    sections: dict[str, str] = field(default_factory=dict)  # `## <Section>` split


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

    Returns None (never raises — the whole parse path is guarded) when:
    resolve.json is unavailable (FM3); the entity_id isn't in resolve, pruned
    below the page-worthiness floor (FM1); the resolve entry is malformed; the
    rendered file is missing (FM1 re-slug/prune); the page's frontmatter is
    empty/unparseable; or the page's frontmatter entity_id contradicts the
    requested id (corruption). If `expected_page_hash` (the hash the vector was
    indexed at) differs from the resolve page_hash (the page was re-rendered
    since indexing), the page is still returned with `stale=True` (FM2)."""
    resolve = _load_resolve()
    if resolve is None:
        return None
    entities = resolve.get("entities", {})
    ent = entities.get(entity_id)
    if not isinstance(ent, dict) or not ent.get("file"):
        return None  # FM1: pruned / unknown id, or malformed resolve entry
    wiki = _wiki_dir()
    assert wiki is not None  # resolve loaded => wiki dir exists
    try:
        text = (wiki / ent["file"]).read_text(encoding="utf-8")
        meta, body = _read_frontmatter(text)
        if not meta:
            return None  # empty / missing / unparseable frontmatter
        # Identity is frontmatter-authoritative (kp domains/wiki/io.py); a page
        # whose own id contradicts the resolve pointer is corruption — drop it
        # rather than attribute the wrong entity's claims.
        if str(meta.get("entity_id", entity_id)) != entity_id:
            return None
        related_titles = [
            entities[rid]["name"]
            for rid in meta.get("related", [])
            if isinstance(entities.get(rid), dict) and entities[rid].get("name")
        ]
        return WikiPage(
            entity_id=entity_id,
            title=str(meta.get("title", ent.get("name", ""))),
            entity_type=str(meta.get("entity_type", ent.get("type", ""))),
            summary=str(meta.get("summary", "")),
            num_sources=int(ent.get("num_sources", meta.get("num_sources", 0)) or 0),
            related=related_titles,
            sources=[str(s) for s in _as_list(meta.get("sources"))],
            stale=expected_page_hash is not None
            and expected_page_hash != ent.get("page_hash"),
            # Lives on the resolve entry, not the .md frontmatter — kp writes
            # it only when synthesizing the entity index. NA's field (and its
            # public MCP key) stays `has_derived` whichever spelling arrives,
            # so external readers of the MCP wiki resource don't break.
            has_derived=_read_user_claims_flag(ent, entity_id),
            body=body,
            sections=_split_body_sections(body),
        )
    except Exception:  # noqa: BLE001 — any parse failure degrades to no wiki hit
        return None


def _read_user_claims_flag(ent: dict, entity_id: str) -> bool:
    """The entity's "carries promoted user claims" flag, under either spelling.

    Returns False when neither key is present — but logs first, because that is
    the one way this adapter can be silently wrong rather than silently empty:
    if kp's schema 2 named the flag something we did not anticipate, every page
    would report False while looking otherwise healthy, and recall would stop
    advertising user synthesis with nothing to show for it. A warning here turns
    that into a grep-able signal.
    """
    for key in _USER_CLAIMS_KEYS:
        if key in ent:
            return bool(ent[key])
    logger.warning(
        "wiki entity %s carries none of %s — if kp renamed the user-claims "
        "flag again, add the new spelling to _USER_CLAIMS_KEYS; until then "
        "this page reports no promoted user claims",
        entity_id,
        _USER_CLAIMS_KEYS,
    )
    return False


def _as_list(value: object) -> list:
    """A list as-is, else []. Guards against a malformed non-list frontmatter
    field (e.g. `sources:` written as a scalar)."""
    return value if isinstance(value, list) else []


def _read_frontmatter(text: str) -> tuple[dict, str]:
    """Split `---`-delimited YAML frontmatter from the free-prose body. Returns
    ({}, "") when the delimiters are missing or the block isn't a YAML mapping;
    may raise yaml.YAMLError on malformed YAML (caller guards)."""
    text = text.strip()
    if not text.startswith(_FRONTMATTER_DELIMITER):
        return {}, ""
    rest = text[len(_FRONTMATTER_DELIMITER) :]
    end = rest.find(f"\n{_FRONTMATTER_DELIMITER}")
    if end == -1:
        return {}, ""
    meta = yaml.safe_load(rest[:end])
    if not isinstance(meta, dict):
        return {}, ""
    body = rest[end + len(_FRONTMATTER_DELIMITER) + 1 :].strip()
    return meta, body


def _split_body_sections(body: str) -> dict[str, str]:
    """Split body by `## <Section>` headers into a snake_case-keyed dict.
    Empty when the body has no `##` headers."""
    # Prepend "\n" so a leading `## X` at position 0 matches the same delimiter
    # as later headers.
    chunks = ("\n" + body).split("\n## ")
    out: dict[str, str] = {}
    for chunk in chunks[1:]:
        head, _, content = chunk.partition("\n")
        key = head.strip().lower().replace(" ", "_")
        if key:
            out[key] = content.strip()
    return out
