"""Record what NA's search shows today, per probe, depth and lane, as JSON.

knowledge-pipeline's searcher port is checked against this output (harvest
format v2, `format_version: 2`). Per probe and depth (5 and 10 chunks) and per
lane it records the raw chunk ranking, with full chunk text, and the items the
lane's reference caller keeps:

- corpus, sessions and notes: MCP `search_knowledge(sources=[lane])`. Corpus
  keeps title exactly as MCP shows it, author and url as `enrich_articles`
  fills them (empty string written as null, as the hub contract
  `documents/knowledge-os/contracts/search.md` in davilayang/data-context-builder
  does) and the saved date. Sessions keep the start date and stored summary,
  notes the note's date, and both their best-ranked chunk as the passage.
- briefs and wiki: voice `recall`'s behaviour, which MCP lacks (no briefs lane)
  or does without (no wiki resolve), read through the same `core.briefs` and
  `knowledge.wiki_pages` calls, since the agent package is not installed in the
  MCP container.

It exits non-zero when `search_knowledge`, which embeds the ask again, keeps
an item the first search did not return; rerun when it does.

It reads the live Chroma, corpus.db, sessions.db, the notes and briefs
directories and kp's wiki files (the `/kp-data` mount), so it runs inside the production MCP
container, whose stdin carries the script itself. The asks (`asks.json`,
`{"<probe_id>": "<ask>"}`) travel as a prepended line built by `--prelude`:

    out=~/GitHub/knowledge-pipeline/data/eval_snapshots/$(date -u +%Y%m%dT%H%M%S)
    mkdir -p "$out"
    { uv run python scripts/harvest_search_baseline.py --prelude < asks.json; \
      cat scripts/harvest_search_baseline.py; } \
      | ssh hcloud 'docker exec -i newsletter-assistant-mcp_server-1 python -' \
      > "$out/harvest.json"

In the same session, copy corpus.db off the VM with SQLite's backup API over a
read-only connection, which takes a consistent snapshot of the live WAL
database without writing to it:

    ssh hcloud 'docker exec newsletter-assistant-mcp_server-1 python -c "import sqlite3; s = sqlite3.connect(\"file:/app/data/corpus.db?mode=ro\", uri=True); d = sqlite3.connect(\"/tmp/corpus.db\"); s.backup(d); d.close()" && docker exec newsletter-assistant-mcp_server-1 sh -c "cat /tmp/corpus.db; rm /tmp/corpus.db"' \
      > "$out/corpus.db"

Both files hold private titles and chunks: they go to knowledge-pipeline's
gitignored `data/eval_snapshots/`, never to a tracked path.
"""

import json
import sys

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from core import briefs, notes
from knowledge import session_store, store, vector_store, wiki_pages
from mcp_server import tools
from mcp_server._internal.uri import piece_uri

DEPTHS = (5, 10)


def harvest(
    asks: dict[str, str],
    depths: tuple[int, ...] = DEPTHS,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    probes: dict[str, Any] = {}
    for probe_id, ask in asks.items():
        per_depth = {}
        for depth in depths:
            where = f"probe {probe_id}, depth {depth}"
            per_depth[str(depth)] = {
                "lanes": {
                    "corpus": _corpus(ask, depth, db_path, where),
                    "sessions": _sessions(ask, depth, where),
                    "notes": _notes_lane(ask, depth, where),
                    "briefs": _briefs_lane(ask, depth),
                    "wiki": _wiki(ask, depth),
                }
            }
        probes[probe_id] = {"ask": ask, "depths": per_depth}
    return {
        "format_version": 2,
        "harvested_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "depths": list(depths),
        "probes": probes,
    }


def _corpus(ask: str, depth: int, db_path: Path, where: str) -> dict[str, Any]:
    hits = vector_store.enrich_articles(
        vector_store.search(ask, n_results=depth), db_path=db_path
    )
    items = []
    for item, _, hit in _mcp_items(
        ask,
        "corpus",
        depth,
        _first_by(hits, lambda h: h.content_id),
        where,
        db_path=db_path,
    ):
        row = store.get_content_by_id(hit.content_id, db_path=db_path)
        stored_at = row.stored_at if row else None
        items.append(
            {
                "uri": item["uri"],
                "title": item["title"],
                "author": hit.author or None,
                "url": hit.url or None,
                "date": stored_at.date().isoformat() if stored_at else None,
                "passages": [hit.chunk],
            }
        )
    return {
        "chunks": [
            {"content_id": h.content_id, "distance": h.distance, "chunk": h.chunk}
            for h in hits
        ],
        "items": items,
    }


def _mcp_items(
    ask: str,
    lane: str,
    depth: int,
    first: dict[str, Any],
    where: str,
    db_path: Path = store.DB_PATH,
) -> list[tuple[dict[str, Any], str, Any]]:
    """MCP `search_knowledge` items for one lane, each with its decoded id and
    the first-ranked chunk of that id from the harvest's own search.
    `search_knowledge` embeds the ask again, so a near-tie at the depth boundary
    can keep an id that search did not return; that exits, to be rerun."""
    out = []
    found = tools.search_knowledge(query=ask, sources=[lane], k=depth, db_path=db_path)
    for item in found["items"]:
        id_ = unquote(item["uri"].rsplit("/", 1)[1])
        if id_ not in first:
            sys.exit(
                f"{where}: {item['uri']} is not in "
                "the first search's chunks (a near-tie re-ranked); rerun"
            )
        out.append((item, id_, first[id_]))
    return out


def _first_by(hits: list[Any], key: Any) -> dict[str, Any]:
    """Each id's first-ranked hit."""
    first: dict[str, Any] = {}
    for h in hits:
        first.setdefault(key(h), h)
    return first


def _sessions(ask: str, depth: int, where: str) -> dict[str, Any]:
    hits = vector_store.search_conversations(ask, n_results=depth)
    items = []
    for item, sid, hit in _mcp_items(
        ask, "sessions", depth, _first_by(hits, lambda h: h.session_id), where
    ):
        row = session_store.get_session(sid)
        items.append(
            {
                "uri": item["uri"],
                "date": row.started_at.date().isoformat() if row else None,
                "summary": (row.summary or None) if row else None,
                "passages": [hit.chunk],
            }
        )
    return {
        "chunks": [
            {"session_id": h.session_id, "distance": h.distance, "chunk": h.chunk}
            for h in hits
        ],
        "items": items,
    }


def _note_id(source_ref: str) -> str:
    return source_ref.removeprefix("local:").removesuffix(".md")


def _notes_lane(ask: str, depth: int, where: str) -> dict[str, Any]:
    hits = vector_store.search_notes(ask, n_results=depth)
    items = []
    for item, note_id, hit in _mcp_items(
        ask, "notes", depth, _first_by(hits, lambda h: _note_id(h.source_ref)), where
    ):
        row = notes.read_note(note_id)
        items.append(
            {
                "uri": item["uri"],
                "title": item["title"],
                "date": row.date.isoformat() if row else None,
                "passages": [hit.chunk],
            }
        )
    return {
        "chunks": [
            {"source_ref": h.source_ref, "distance": h.distance, "chunk": h.chunk}
            for h in hits
        ],
        "items": items,
    }


def _file(hit: Any) -> str:
    return str(hit.source_ref).removeprefix("local:")


def _briefs_lane(ask: str, depth: int) -> dict[str, Any]:
    """Voice `recall`'s briefs behaviour at this depth: a hit's file name maps to
    its brief, one item per brief in rank order, a file not on disk dropped. MCP
    has no briefs lane, and the agent package is not in the MCP container, so
    this follows the voice code with the same `core.briefs` reads. Each chunk
    record also carries the `brief_id` from that file's frontmatter (null when
    the file is gone), since a brief's filename holds only its first 8 chars."""
    hits = vector_store.search_briefings(ask, n_results=depth)
    by_name = {r.path.name: r for r in briefs.list_briefs(limit=1_000_000)}
    items = []
    seen: set[str] = set()
    for h in hits:
        name = _file(h)
        if name in seen:
            continue
        seen.add(name)
        row = by_name.get(name)
        if row is None:
            continue
        items.append(
            {
                "uri": piece_uri("brief", row.brief_id),
                "title": row.title,
                "date": row.drafted_at.date().isoformat(),
                "meta": {"status": row.status},
            }
        )
    return {
        "chunks": [
            {
                "source_ref": h.source_ref,
                "brief_id": (row.brief_id if (row := by_name.get(_file(h))) else None),
                "distance": h.distance,
                "chunk": h.chunk,
            }
            for h in hits
        ],
        "items": items,
    }


def _wiki(ask: str, depth: int) -> dict[str, Any]:
    """Voice `recall`'s wiki behaviour at this depth: each hit resolves to its
    page through kp's wiki files, with the hit's page_hash so a page rendered
    since indexing comes back stale, and a pruned page is dropped. `related`
    keeps the first four, the most the search contract carries."""
    hits = vector_store.search_wiki(ask, n_results=depth)
    items = []
    for h in hits:
        page = wiki_pages.fetch_entity(h.entity_id, h.page_hash)
        if page is None:
            continue
        items.append(
            {
                "uri": piece_uri("wiki", h.entity_id),
                "title": page.title,
                "summary": page.summary,
                "meta": {
                    "num_sources": page.num_sources,
                    "stale": page.stale,
                    "related": page.related[:4],
                    "has_user_notes": page.has_derived,
                },
            }
        )
    return {
        "chunks": [
            {"entity_id": h.entity_id, "distance": h.distance, "chunk": h.summary}
            for h in hits
        ],
        "items": items,
    }


def prelude(asks_json: str) -> str:
    """The line prepended to this script so the container run gets its asks:
    the JSON text as a Python string literal, parsed there."""
    return f"import json; ASKS = json.loads({asks_json!r})"


if __name__ == "__main__":
    if sys.argv[1:] == ["--prelude"]:
        print(prelude(sys.stdin.read()))
    else:
        asks = globals().get("ASKS") or json.load(sys.stdin)
        print(json.dumps(harvest(asks)))
