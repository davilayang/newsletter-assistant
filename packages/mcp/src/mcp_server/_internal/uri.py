"""URI parsing/building for MCP resource handlers.

Convention: `<entity>://<qualifier>/<identifier>` (see spec §3.1).
Qualifiers in URIs use hyphens (`the-batch`); DB source_keys use
underscores (`the_batch`). This module is the only place that mapping
lives.
"""

from urllib.parse import quote, unquote, urlparse


def source_key_to_qualifier(source_key: str) -> str:
    """DB source_key → URI qualifier (`the_batch` → `the-batch`)."""
    return source_key.replace("_", "-")


def qualifier_to_source_key(qualifier: str) -> str:
    """URI qualifier → DB source_key (`the-batch` → `the_batch`)."""
    return qualifier.replace("-", "_")


def parse_article_uri(uri: str) -> tuple[str, str]:
    """Parse `article://{qualifier}/{id}` → (source_key, content_id)."""
    parsed = urlparse(uri)
    if parsed.scheme != "article":
        raise ValueError(f"expected article:// URI, got {uri!r}")
    source_key = qualifier_to_source_key(parsed.netloc)
    content_id = parsed.path.lstrip("/")
    if not source_key or not content_id:
        raise ValueError(f"malformed article URI: {uri!r}")
    return source_key, content_id


def build_article_uri(source_key: str, content_id: str) -> str:
    """Build `article://{qualifier}/{id}` from DB values."""
    return f"article://{source_key_to_qualifier(source_key)}/{content_id}"


def decode_id_segment(segment: str) -> str:
    """`kos://` id segment → stored id. FastMCP passes template params undecoded."""
    return unquote(segment)


def encode_id_segment(id: str) -> str:
    """Stored id → one `kos://` path segment (`/`, `?`, `#` escaped; `:` kept)."""
    return quote(id, safe=":")


def piece_uri(kind: str, id: str) -> str:
    """`kos://piece/{kind}/{id}`, the one URI a piece has."""
    return f"kos://piece/{kind}/{encode_id_segment(id)}"
