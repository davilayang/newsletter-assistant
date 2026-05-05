# core/registry.py
# Cached loaders for YAML config files used across the project.
#
# Why this exists:
#   Several modules (agent.subscriptions.registry, frontend.page,
#   knowledge.fetcher.orchestrator) used to each open subscriptions.yaml and
#   call yaml.safe_load independently. That meant the same file was parsed 3+
#   times per process and any schema change had to be threaded through every
#   caller. Single-caller YAMLs (models.yaml, speech_replacements.yaml,
#   quick_replies.yaml) also funneled through this module so error handling
#   and caching are uniform.
#
# Not included here (each owns specific typed parsing already):
#   - relations.yaml      → core.relations.load_relations
#   - lenses.yaml         → agent.memory.lenses.load_lenses
#   - help.yaml           → agent.help.load_help
#   - themes/<name>.yaml  → frontend.theme.Theme
#
# Loaders are @functools.cache'd — first call reads from disk, subsequent
# calls return the same parsed object. Tests can call <loader>.cache_clear()
# to force a re-read.

import functools

from pathlib import Path
from typing import Any, Literal

import yaml

from core.config import settings

SourceType = Literal[
    "listing_based", "content_email", "rss_podcast", "youtube_playlist"
]
TierName = Literal["youtube_captions", "groq_whisper", "jina", "rapidapi", "tavily"]

# Per-type fetch_tiers defaults — applied when a subscription omits the
# fetch_tiers field. Keep them conservative; subscriptions with non-default
# preferences (e.g. Lex Fridman, where show notes embed YT links) declare
# fetch_tiers explicitly.
_DEFAULT_TIERS: dict[str, tuple[str, ...]] = {
    "rss_podcast": ("groq_whisper",),
    "listing_based": ("jina", "rapidapi"),
    "content_email": ("jina",),
    "youtube_playlist": ("youtube_captions",),
}

_KNOWN_TIERS: frozenset[str] = frozenset(
    ("youtube_captions", "groq_whisper", "jina", "rapidapi", "tavily")
)


def _validate_entry(key: str, raw: Any) -> dict[str, Any]:
    """Validate a raw YAML entry and return it with `fetch_tiers` filled in.

    Required-field enforcement happens here so dispatch sites can do direct
    attribute access (``cfg["type"]``, ``cfg["feed_url"]``) without defensive
    `.get()` defaults masking misconfiguration.

    Raises ValueError with a contextual message on missing or malformed fields.
    """

    def _err(msg: str) -> ValueError:
        return ValueError(f"subscriptions.yaml[{key!r}]: {msg}")

    if not isinstance(raw, dict):
        raise _err(f"entry must be a mapping, got {type(raw).__name__}")

    src_type = raw.get("type")
    if src_type not in _DEFAULT_TIERS:
        raise _err(
            f"missing or unknown 'type' (got {src_type!r}); "
            f"expected one of {sorted(_DEFAULT_TIERS.keys())}"
        )

    label = raw.get("label")
    if not isinstance(label, str) or not label:
        raise _err("missing 'label'")

    aliases = raw.get("speech_aliases")
    if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
        raise _err("missing or malformed 'speech_aliases' (must be list[str])")

    query = raw.get("query")
    feed_url = raw.get("feed_url")
    playlist_id = raw.get("playlist_id")
    if src_type in ("listing_based", "content_email"):
        if not isinstance(query, str) or not query:
            raise _err(f"type={src_type} requires non-empty 'query' (Gmail search)")
        if feed_url is not None or playlist_id is not None:
            raise _err(f"type={src_type} must not set 'feed_url' or 'playlist_id'")
    elif src_type == "rss_podcast":
        if not isinstance(feed_url, str) or not feed_url:
            raise _err("type=rss_podcast requires non-empty 'feed_url'")
        if query is not None or playlist_id is not None:
            raise _err("type=rss_podcast must not set 'query' or 'playlist_id'")
    elif src_type == "youtube_playlist":
        if not isinstance(playlist_id, str) or not playlist_id:
            raise _err(
                "type=youtube_playlist requires non-empty 'playlist_id' "
                "(e.g. 'PLS3615GtilzBoe1fmujEOh8PsKUdnFZco')"
            )
        if query is not None or feed_url is not None:
            raise _err(
                "type=youtube_playlist must not set 'query' or 'feed_url' "
                "(use 'playlist_id' instead)"
            )

    raw_tiers = raw.get("fetch_tiers")
    if raw_tiers is None:
        tiers: tuple[str, ...] = _DEFAULT_TIERS[src_type]
    else:
        if not isinstance(raw_tiers, list) or not raw_tiers:
            raise _err("'fetch_tiers' must be a non-empty list")
        unknown = [t for t in raw_tiers if t not in _KNOWN_TIERS]
        if unknown:
            raise _err(
                f"'fetch_tiers' has unknown tier(s) {unknown!r}; "
                f"valid tiers: {sorted(_KNOWN_TIERS)}"
            )
        tiers = tuple(raw_tiers)

    domains_raw = raw.get("domains")
    if domains_raw is not None and not isinstance(domains_raw, list):
        raise _err("'domains' must be a list of strings")

    # Return the original entry with fetch_tiers filled in so dispatch sites
    # can rely on the field always being present. Keep all other keys as-is
    # (chip_label, favicon_domain, domains, etc.) for callers that need them.
    validated = dict(raw)
    validated["fetch_tiers"] = list(tiers)
    return validated


def _load_yaml(path: Path) -> Any:
    """Open and parse a YAML file. Raises FileNotFoundError or YAMLError on bad input."""
    with path.open() as f:
        return yaml.safe_load(f)


@functools.cache
def load_subscriptions() -> dict[str, dict[str, Any]]:
    """Return validated subscription configs keyed by subscription name.

    Single source of truth for ``config/subscriptions.yaml``. Each entry is
    validated at load time:
      - ``type`` is required and must be one of ``listing_based``,
        ``content_email``, ``rss_podcast``.
      - ``query`` is required for email-backed types; ``feed_url`` is
        required for ``rss_podcast``.
      - ``label`` and ``speech_aliases`` are required.
      - ``fetch_tiers`` is filled in from a per-type default when omitted.

    Misconfigured entries raise ValueError at load time so the agent fails
    fast at startup rather than dispatching incorrectly later.
    """
    raw = _load_yaml(settings.paths.subscriptions_yaml) or {}
    return {key: _validate_entry(key, entry) for key, entry in raw.items()}


@functools.cache
def load_models() -> dict:
    """Return the parsed config/models.yaml."""
    return _load_yaml(settings.paths.models_yaml)


@functools.cache
def load_speech_replacements() -> list[dict]:
    """Return the parsed config/speech_replacements.yaml as a list of rules."""
    return _load_yaml(settings.paths.speech_replacements_yaml)


@functools.cache
def load_quick_replies() -> dict:
    """Return the parsed config/quick_replies.yaml."""
    return _load_yaml(settings.paths.quick_replies_yaml)
