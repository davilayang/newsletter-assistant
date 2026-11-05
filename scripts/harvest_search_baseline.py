"""Record what NA's corpus search shows today, per probe and depth, as JSON.

The searcher port in knowledge-pipeline is checked against this output: per
probe and depth, the raw chunk ranking (`vector_store.search`) and the items
MCP `search_knowledge(sources=["corpus"])` keeps, with author/url as
`enrich_articles` fills them and the saved date. Empty strings are written as
null, as the search contract does.

It reads the live Chroma and corpus.db, so run it inside the production MCP
container. The container's stdin carries the script itself, so the asks are
prepended as an `ASKS = {...}` line:

    { echo "ASKS = $(cat asks.json)"; cat scripts/harvest_search_baseline.py; } \\
      | ssh hcloud 'docker exec -i newsletter-assistant-mcp_server-1 python -' > harvest.json

Locally (`asks.json` is `{"<probe_id>": "<ask>"}`):

    uv run python scripts/harvest_search_baseline.py < asks.json
"""

import json
import sys

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from knowledge import store, vector_store
from mcp_server import tools
from mcp_server._internal.uri import piece_uri

DEPTHS = (5, 10)


def harvest(
    asks: dict[str, str],
    depths: tuple[int, ...] = DEPTHS,
    db_path: Path = store.DB_PATH,
) -> dict[str, Any]:
    probes: dict[str, Any] = {}
    for pid, ask in asks.items():
        per_depth = {}
        for depth in depths:
            hits = vector_store.enrich_articles(
                vector_store.search(ask, n_results=depth), db_path=db_path
            )
            by_uri = {piece_uri("corpus", h.content_id): h for h in reversed(hits)}
            items = []
            for it in tools.search_knowledge(
                query=ask, sources=["corpus"], k=depth, db_path=db_path
            )["items"]:
                hit = by_uri.get(it["uri"])
                row = (
                    store.get_content_by_id(hit.content_id, db_path=db_path)
                    if hit
                    else None
                )
                items.append(
                    {
                        "uri": it["uri"],
                        "title": it["title"] or None,
                        "author": (hit.author if hit else "") or None,
                        "url": (hit.url if hit else "") or None,
                        "date": row.stored_at.date().isoformat() if row else None,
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
        probes[pid] = {"ask": ask, "depths": per_depth}
    return {
        "harvested_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "depths": list(depths),
        "probes": probes,
    }


if __name__ == "__main__":
    asks = globals().get("ASKS") or json.load(sys.stdin)
    print(json.dumps(harvest(asks)))
