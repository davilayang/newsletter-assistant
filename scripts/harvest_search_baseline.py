"""Record what NA's corpus search shows today, per probe and depth, as JSON.

knowledge-pipeline's searcher port is checked against this output. Per probe
and depth (5 and 10 chunks) it records the raw chunk ranking from
`vector_store.search`, with full chunk text, and the items MCP
`search_knowledge(sources=["corpus"])` keeps: title exactly as MCP shows it,
author and url as `enrich_articles` fills them (empty string written as null,
as the hub contract `documents/knowledge-os/contracts/search.md` in
davilayang/data-context-builder does), and the saved date. It exits non-zero
when `search_knowledge`, which embeds the ask again, keeps an item the first
search did not return; rerun when it does.

It reads the live Chroma and corpus.db, so it runs inside the production MCP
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

from knowledge import store, vector_store
from mcp_server import tools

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
            hits = vector_store.enrich_articles(
                vector_store.search(ask, n_results=depth), db_path=db_path
            )
            # Reversed so the first-ranked chunk of each item wins.
            by_id = {h.content_id: h for h in reversed(hits)}
            items = []
            for item in tools.search_knowledge(
                query=ask, sources=["corpus"], k=depth, db_path=db_path
            )["items"]:
                hit = by_id.get(unquote(item["uri"].rsplit("/", 1)[1]))
                if hit is None:
                    sys.exit(
                        f"probe {probe_id}, depth {depth}: {item['uri']} is not in "
                        "the first search's chunks (a near-tie re-ranked); rerun"
                    )
                row = store.get_content_by_id(hit.content_id, db_path=db_path)
                stored_at = row.stored_at if row else None
                items.append(
                    {
                        "uri": item["uri"],
                        "title": item["title"],
                        "author": hit.author or None,
                        "url": hit.url or None,
                        "date": stored_at.date().isoformat() if stored_at else None,
                    }
                )
            per_depth[str(depth)] = {
                "chunks": [
                    {
                        "content_id": h.content_id,
                        "distance": h.distance,
                        "chunk": h.chunk,
                    }
                    for h in hits
                ],
                "items": items,
            }
        probes[probe_id] = {"ask": ask, "depths": per_depth}
    return {
        "harvested_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "depths": list(depths),
        "probes": probes,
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
