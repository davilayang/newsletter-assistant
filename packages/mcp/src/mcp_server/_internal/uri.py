"""URI building/parsing for MCP resources.

Every resource is `kos://<class>/...`; a piece is `kos://piece/<kind>/<id>`.
A stored id becomes one path segment with `/`, `?` and `#` escaped, because
FastMCP matches each template parameter with `[^/]+` and passes it through
undecoded. This module is the only place that encoding lives.
"""

from urllib.parse import quote, unquote


def encode_id_segment(id: str) -> str:
    """Stored id → one `kos://` path segment (`/`, `?`, `#` escaped; `:` kept)."""
    return quote(id, safe=":")


def decode_id_segment(segment: str) -> str:
    """`kos://` id segment → stored id. FastMCP passes template params undecoded."""
    return unquote(segment)


def piece_uri(kind: str, id: str) -> str:
    """`kos://piece/{kind}/{id}`, the one URI a piece has."""
    return f"kos://piece/{kind}/{encode_id_segment(id)}"
