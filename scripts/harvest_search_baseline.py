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

`search_knowledge` embeds the ask again, so for corpus, sessions and notes it
exits non-zero when MCP keeps a different set of ids from the first search's,
after that lane's drop rule; rerun when it does. A pure reorder is kept, in
MCP's order, since the port check tolerates tie swaps. It also exits when a
source does not read back: brief hits with no brief on disk (an unreadable
directory, or an index whose briefs were all deleted), wiki hits with no
loadable `resolve.json`, or a wiki hit whose page file resolve.json names is
missing on disk (a partial copy). An empty or short reference would let a
broken searcher pass.

It reads Chroma, corpus.db, sessions.db, the notes and briefs directories and
kp's wiki files. The port check compares against copies of every one of them
taken in the same session as the harvest, so both sides see the same data. Two
ways to run it, both read-only on the VM, writing to the same place:

    out=~/GitHub/knowledge-pipeline/data/eval_snapshots/$(date -u +%Y%m%dT%H%M%S)
    mkdir -p "$out/na" "$out/kp"

Locally, against read-only copies plus a tunnel to kp's Chroma, which listens
only on the VM's loopback. Here the only live input is Chroma, which is why the
harvest runs straight after the copy. `sqlite3 -readonly .dump` reads each live
WAL database without writing to it, and NA's settings require a `queue.db`
beside `SIBLING_DATA_DIR`, so an empty one stands in:

    for db in corpus sessions; do
      ssh hcloud "sqlite3 -readonly ~/newsletter-assistant/data/$db.db .dump" \
        | sqlite3 "$out/na/$db.db"
    done
    rsync -a hcloud:newsletter-assistant/data/notes \
      hcloud:newsletter-assistant/data/briefs "$out/na/"
    rsync -a hcloud:knowledge-pipeline/data/wiki "$out/kp/"
    touch "$out/kp/queue.db"
    ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 hcloud &
    DATA_DIR="$out/na" SIBLING_DATA_DIR="$out/kp" \
      CHROMA_HOST=127.0.0.1 CHROMA_PORT=18000 \
      uv run python scripts/harvest_search_baseline.py < asks.json > "$out/harvest.json"
    kill %1

Or inside the production MCP container, which has every source mounted, with
the script on stdin and the asks (`asks.json`, `{"<probe_id>": "<ask>"}`) as a
prepended line built by `--prelude`:

    { uv run python scripts/harvest_search_baseline.py --prelude < asks.json; \
      cat scripts/harvest_search_baseline.py; } \
      | ssh hcloud 'docker exec -i newsletter-assistant-mcp_server-1 python -' \
      > "$out/harvest.json"

In that case copy the same sources in the same session: corpus.db and
sessions.db with the `.dump` loop above, and the notes, briefs and wiki
directories with the two `rsync` lines. The container reads live files, so the
copies and the harvest can differ if anything is written in between.

Every output holds private titles and chunks: it goes to knowledge-pipeline's
gitignored `data/eval_snapshots/`, never to a tracked path.
"""

import json
import sys

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from core import briefs, notes
from knowledge import session_store, store, vector_store, wiki_pages
from mcp_server import tools

# The MCP package README names `_internal.uri` the single kos:// uri encoder.
from mcp_server._internal.uri import decode_id_segment, piece_uri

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
                    "briefs": _briefs_lane(ask, depth, where),
                    "wiki": _wiki(ask, depth, where),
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
        lambda cid: store.get_content_by_id(cid, db_path=db_path) is not None,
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
    keep: Callable[[str], bool],
    where: str,
    db_path: Path = store.DB_PATH,
) -> list[tuple[dict[str, Any], str, Any]]:
    """MCP `search_knowledge` items for one lane, each with its decoded id and
    the first-ranked chunk of that id from the harvest's own search.

    `search_knowledge` embeds the ask again, so a near-tie at the depth boundary
    can rank differently. The first search's ids, with the lane's own drop rule
    (`keep`) applied, must be the same set as MCP's ids; an id kept by one and
    not the other exits, to be rerun. A pure reorder is kept, in MCP's order,
    since the port check tolerates tie swaps."""
    found = tools.search_knowledge(query=ask, sources=[lane], k=depth, db_path=db_path)
    items = found["items"]
    got = [decode_id_segment(item["uri"].rsplit("/", 1)[1]) for item in items]
    expected = [id_ for id_ in first if id_ and keep(id_)]
    if set(got) != set(expected):
        sys.exit(
            f"{where}: MCP kept {got}, the first search gives {expected} "
            "(a near-tie re-ranked); rerun"
        )
    return [(item, id_, first[id_]) for item, id_ in zip(items, got)]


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
        ask,
        "sessions",
        depth,
        _first_by(hits, lambda h: h.session_id),
        _session_stored,
        where,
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


def _session_stored(session_id: str) -> bool:
    """MCP's sessions drop rule: a session no longer stored, or whose row does
    not parse, is dropped."""
    try:
        return session_store.get_session(session_id) is not None
    except ValueError:
        return False


def _note_id(source_ref: str) -> str:
    return source_ref.removeprefix("local:").removesuffix(".md")


def _notes_lane(ask: str, depth: int, where: str) -> dict[str, Any]:
    hits = vector_store.search_notes(ask, n_results=depth)
    items = []
    for item, note_id, hit in _mcp_items(
        ask,
        "notes",
        depth,
        _first_by(hits, lambda h: _note_id(h.source_ref)),
        lambda note_id: notes.read_note(note_id) is not None,
        where,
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


def _briefs_lane(ask: str, depth: int, where: str) -> dict[str, Any]:
    """Voice `recall`'s briefs behaviour at this depth: a hit's file name maps to
    its brief, one item per brief in rank order, a file not on disk dropped. MCP
    has no briefs lane, and the agent package is not in the MCP container, so
    this follows the voice code with the same `core.briefs` reads. Each chunk
    record also carries the `brief_id` from that file's frontmatter (null when
    the file is gone), since a brief's filename holds only its first 8 chars.

    Hits with no brief reading back means the briefs directory is missing or
    unreadable, or the index still holds briefs that were all deleted; either
    way it exits, since an empty reference would match any searcher."""
    hits = vector_store.search_briefings(ask, n_results=depth)
    by_name = {r.path.name: r for r in briefs.list_briefs(limit=1_000_000)}
    if hits and not by_name:
        sys.exit(f"{where}: {len(hits)} brief hits but no brief reads back from briefs")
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


def _exit_if_page_file_missing(entity_id: str, where: str) -> None:
    """Exit when resolve.json names a page file for this entity that is not on
    disk, resolved the way `fetch_entity` resolves it."""
    resolve = wiki_pages._load_resolve() or {}
    ent = resolve.get("entities", {}).get(entity_id)
    wiki = wiki_pages._wiki_dir()
    if isinstance(ent, dict) and ent.get("file") and wiki is not None:
        if not (wiki / ent["file"]).exists():
            sys.exit(
                f"{where}: wiki entity {entity_id} points at {ent['file']}, "
                "which is not on disk (partial copy of kp's wiki?)"
            )


def _wiki(ask: str, depth: int, where: str) -> dict[str, Any]:
    """Voice `recall`'s wiki behaviour at this depth: each hit resolves to its
    page through kp's wiki files, with the hit's page_hash so a page rendered
    since indexing comes back stale, and a pruned page is dropped. `related` is
    the page field, capped at 4; voice's rendering cleanup is not applied.

    Hits with an unreadable `resolve.json` would drop every page and leave an
    empty reference that any searcher matches; that exits instead. It reads
    resolve.json through `wiki_pages`' own loader, the one `fetch_entity` uses.
    A dropped hit whose resolve entry names a page file missing on disk means a
    partial copy of kp's wiki, and also exits."""
    hits = vector_store.search_wiki(ask, n_results=depth)
    if hits and wiki_pages._load_resolve() is None:
        sys.exit(f"{where}: {len(hits)} wiki hits but resolve.json does not load")
    items = []
    for h in hits:
        page = wiki_pages.fetch_entity(h.entity_id, h.page_hash)
        if page is None:
            _exit_if_page_file_missing(h.entity_id, where)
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
