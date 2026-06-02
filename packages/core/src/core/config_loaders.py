# core/config_loaders.py
# Cached loaders for YAML config files used across the project.
# (Renamed from `core.registry` on 2026-05-26 — the old name implied
# this module owned a subscription-only loader, but it actually
# carries the loaders for every shared YAML except relations / help /
# themes. The new name reflects scope honestly.)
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
#   - help.yaml           → agent.help.load_help
#   - themes/<name>.yaml  → frontend.theme.Theme
#
# Loaders are @functools.cache'd — first call reads from disk, subsequent
# calls return the same parsed object. Tests can call <loader>.cache_clear()
# to force a re-read.

import copy
import functools

from pathlib import Path
from typing import Any, Literal, assert_never, cast, get_args

import yaml

from core.config import settings

# `Literal` is the single source of truth for both the type (used in
# annotations) and the runtime frozenset (used for membership checks). Adding
# a new value means editing one line.
SourceType = Literal[
    "email_listing", "email_content", "rss_podcast", "youtube_playlist", "kp_queue"
]
SOURCE_TYPES: frozenset[str] = frozenset(get_args(SourceType))

# Names of valid fetch tiers. The orchestrator
# (`knowledge.fetcher.orchestrator._TIER_FETCHERS`) imports `KNOWN_TIERS` and
# asserts at module load that every name has an implementation; otherwise
# startup fails with "tier registry drift". Adding a new tier means adding a
# name here AND a fetcher implementation there in the same commit.
TierName = Literal[
    "youtube_captions",
    "groq_whisper",
    "jina",
    "rapidapi",
    "tavily",
    "arxiv",
    "pdf",
    "facebook_scraper_api4",
    "facebook_scraper3",
]
KNOWN_TIERS: frozenset[str] = frozenset(get_args(TierName))


# TODO: should be possible with pydantic validation?
def _validate_entry(key: str, raw: Any) -> dict[str, Any]:
    """Validate a raw YAML entry and return it (no defaulting — every required
    field must be set explicitly; YAML is the schema source of truth).

    Required-field enforcement happens here so dispatch sites can do direct
    attribute access (``cfg["type"]``, ``cfg["type_attrs"]["feed_url"]``)
    without defensive `.get()` defaults masking misconfiguration.

    Raises ValueError with a contextual message on missing or malformed fields.
    """

    def _err(msg: str) -> ValueError:
        return ValueError(f"subscriptions.yaml[{key!r}]: {msg}")

    if not isinstance(raw, dict):
        raise _err(f"entry must be a mapping, got {type(raw).__name__}")

    src_type_raw = raw.get("type")
    if src_type_raw not in SOURCE_TYPES:
        raise _err(
            f"missing or unknown 'type' (got {src_type_raw!r}); "
            f"expected one of {sorted(SOURCE_TYPES)}"
        )
    # Narrow from `Any` to `SourceType` so the dispatch chain below is
    # exhaustiveness-checked by mypy. The membership check above guarantees
    # the value is one of the Literal members.
    src_type: SourceType = cast(SourceType, src_type_raw)

    label = raw.get("label")
    if not isinstance(label, str) or not label:
        raise _err("missing 'label'")

    aliases = raw.get("speech_aliases")
    if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
        raise _err("missing or malformed 'speech_aliases' (must be list[str])")

    # Per-type config lives under `type_attrs` (a nested mapping) — keeps the
    # top-level shape clean and makes the per-type contract obvious.
    type_attrs = raw.get("type_attrs")
    if not isinstance(type_attrs, dict):
        raise _err("'type_attrs' is required (mapping of type-specific fields)")

    # Reject mis-placed type fields at the top level — common mistake when
    # editing the YAML by hand. Catch it loudly rather than silently ignoring.
    for misplaced in ("query", "feed_url", "playlist_id", "domains", "queue_db_path"):
        if misplaced in raw:
            raise _err(
                f"{misplaced!r} must live under 'type_attrs', not at the top level"
            )

    # Per-type required field + forbidden-field check. The match exhausts
    # SourceType so mypy flags any new variant that lands without its own
    # arm via the assert_never fall-through.
    query = type_attrs.get("query")
    feed_url = type_attrs.get("feed_url")
    playlist_id = type_attrs.get("playlist_id")
    queue_db_path = type_attrs.get("queue_db_path")

    def _require_str(name: str, value: Any, hint: str = "") -> None:
        if not isinstance(value, str) or not value:
            suffix = f" ({hint})" if hint else ""
            raise _err(
                f"type={src_type} requires non-empty 'type_attrs.{name}'{suffix}"
            )

    def _forbid(*names: str) -> None:
        for name in names:
            if type_attrs.get(name) is not None:
                raise _err(f"type={src_type} must not set 'type_attrs.{name}'")

    match src_type:
        case "email_listing" | "email_content":
            _require_str("query", query, "Gmail search")
            _forbid("feed_url", "playlist_id", "queue_db_path")
        case "rss_podcast":
            _require_str("feed_url", feed_url)
            _forbid("query", "playlist_id", "queue_db_path")
        case "youtube_playlist":
            _require_str(
                "playlist_id",
                playlist_id,
                "e.g. 'PLS3615GtilzBoe1fmujEOh8PsKUdnFZco'",
            )
            _forbid("query", "feed_url", "queue_db_path")
        case "kp_queue":
            # Listing comes from Notion (NOTION_QUEUE_* env vars); this path
            # points at kp's local SQLite cache that short-circuits NA's fetch
            # when kp already extracted the item.
            _require_str(
                "queue_db_path",
                queue_db_path,
                "filesystem path to kp's queue.db, e.g. "
                "'~/GitHub/knowledge-pipeline/data/queue.db'",
            )
            _forbid("query", "feed_url", "playlist_id")
        case _:
            assert_never(src_type)

    default_author = raw.get("default_author")
    if default_author is not None and not isinstance(default_author, str):
        raise _err("'default_author' must be a string when set")

    if "fetch_tiers" in raw:
        raise _err(
            "'fetch_tiers' is no longer a subscription field — fetch tier "
            "dispatch is owned by the orchestrator via URL-kind. Remove the key."
        )

    domains_raw = type_attrs.get("domains")
    if domains_raw is not None and not isinstance(domains_raw, list):
        raise _err("'type_attrs.domains' must be a list of strings")

    # Deep-copy so a mutation in one caller (e.g. test patching) doesn't
    # leak into another via the @functools.cache'd return value.
    return copy.deepcopy(raw)


def _load_yaml(path: Path) -> Any:
    """Open and parse a YAML file. Raises FileNotFoundError or YAMLError on bad input."""
    with path.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


@functools.cache
def load_subscriptions() -> dict[str, dict[str, Any]]:
    """Return validated subscription configs keyed by subscription name.

    Single source of truth for ``config/subscriptions.yaml``. Each entry is
    validated at load time:
      - ``type`` is required and must be one of ``email_listing``,
        ``email_content``, ``rss_podcast``, ``youtube_playlist``, ``kp_queue``.
      - ``query`` is required for email-backed types; ``feed_url`` is
        required for ``rss_podcast``; ``playlist_id`` is required for
        ``youtube_playlist``; ``queue_db_path`` is required for ``kp_queue``.
      - ``label`` and ``speech_aliases`` are required.

    Fetch tier dispatch is no longer a YAML concern — the orchestrator's
    ``_TIERS_BY_URL_KIND`` is the single source of truth. The validator
    actively rejects a legacy ``fetch_tiers`` key so stale configs surface
    fast instead of silently being ignored.

    Misconfigured entries raise ValueError at load time so the agent fails
    fast at startup rather than dispatching incorrectly later.
    """
    raw = _load_yaml(settings.paths.subscriptions_yaml) or {}
    return {key: _validate_entry(key, entry) for key, entry in raw.items()}


@functools.cache
def load_models() -> dict[str, Any]:
    """Return the parsed config/models.yaml.

    Raises ValueError if the file is empty or doesn't parse to a mapping —
    the agent can't start without model configuration, so surfacing this at
    load time beats a cryptic ``NoneType is not subscriptable`` at first use.
    """
    path = settings.paths.models_yaml
    raw = _load_yaml(path)
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"models.yaml at {path} is empty or not a mapping")
    return raw


@functools.cache
def load_speech_replacements() -> list[dict[str, Any]]:
    """Return the parsed config/speech_replacements.yaml as a list of rules.

    An empty file is valid (no replacements) and returns ``[]``; a malformed
    file (not a list) raises ValueError so the misconfiguration surfaces fast.
    """
    path = settings.paths.speech_replacements_yaml
    raw = _load_yaml(path)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"speech_replacements.yaml at {path} must be a list of rules")
    return raw


@functools.cache
def load_quick_replies() -> list[dict[str, Any]]:
    """Return the parsed config/quick_replies.yaml as a list of chip presets.

    The file is a top-level YAML sequence of ``{label, message, ...}``
    entries — the consumer (``frontend.page._load_quick_replies``)
    iterates it directly. An empty file is valid (no quick replies) and
    returns ``[]``; a malformed file (not a list) raises ValueError so
    misconfiguration surfaces fast.
    """
    path = settings.paths.quick_replies_yaml
    raw = _load_yaml(path)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"quick_replies.yaml at {path} must be a list")
    return raw
