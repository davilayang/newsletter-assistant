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

import functools

from pathlib import Path
from typing import Annotated, Any, Literal, get_args

import yaml

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from core.config import settings

# `Literal` is the single source of truth for both the type (used in
# annotations) and the runtime frozenset (used for membership checks). Adding
# a new value means editing one line.
SourceType = Literal[
    "email_listing", "email_content", "rss_podcast", "youtube_playlist", "kp_queue"
]
SOURCE_TYPES: frozenset[str] = frozenset(get_args(SourceType))

# Names of valid fetch tiers. Cross-checked at orchestrator import time
# against `_LOCAL_TIER_FETCHERS` (locally-implemented tiers) ∪
# `_SERVICE_TIER_NAMES` (service-handled tier names kept here as
# placeholders so old subscription configs still parse). Drift trips a
# module-load assertion. Adding a new local tier means adding both a name
# here and a fetcher implementation in the orchestrator's local registry
# in the same commit; adding a service-handled name only needs an entry
# here plus `_SERVICE_TIER_NAMES`.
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
    "kp_queue_cache",
]
KNOWN_TIERS: frozenset[str] = frozenset(get_args(TierName))


# Subscription entry schema — pydantic discriminated union over `type`.
#
# Each `_*Attrs` model declares the per-type `type_attrs` shape with
# `extra="forbid"` so cross-type fields (e.g. `feed_url` under an
# `email_listing` entry) are rejected automatically. The base `_BaseEntry`
# also forbids unknown top-level keys, catching misplaced fields like
# `feed_url` at the entry root.


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _EmailAttrs(_StrictModel):
    query: str = Field(min_length=1, description="Gmail search query")
    domains: list[str] | None = None


class _RssAttrs(_StrictModel):
    feed_url: str = Field(min_length=1)


class _YoutubeAttrs(_StrictModel):
    playlist_id: str = Field(
        min_length=1,
        description="e.g. 'PLS3615GtilzBoe1fmujEOh8PsKUdnFZco'",
    )


class _KpQueueAttrs(_StrictModel):
    """Listing comes from Notion (NOTION_QUEUE_* env vars); the cache tier
    reads `settings.kp_queue_db_path` (derived from SIBLING_DATA_DIR). No
    per-subscription config needed — empty `type_attrs: {}` is the contract.

    Intentionally body-less: the inherited `extra="forbid"` is what
    enforces the empty-shape contract. Do not delete as vestigial.
    """


class _BaseEntry(_StrictModel):
    label: str = Field(min_length=1)
    speech_aliases: list[str] = Field(min_length=1)
    default_author: str | None = None
    chip_label: str | None = None
    favicon_domain: str | None = None


class _EmailEntry(_BaseEntry):
    type: Literal["email_listing", "email_content"]
    type_attrs: _EmailAttrs


class _RssEntry(_BaseEntry):
    type: Literal["rss_podcast"]
    type_attrs: _RssAttrs


class _YoutubeEntry(_BaseEntry):
    type: Literal["youtube_playlist"]
    type_attrs: _YoutubeAttrs


class _KpQueueEntry(_BaseEntry):
    type: Literal["kp_queue"]
    type_attrs: _KpQueueAttrs


SubscriptionEntry = Annotated[
    _EmailEntry | _RssEntry | _YoutubeEntry | _KpQueueEntry,
    Field(discriminator="type"),
]
_ENTRY_ADAPTER: TypeAdapter[Any] = TypeAdapter(SubscriptionEntry)


def _validate_entry(key: str, raw: Any) -> dict[str, Any]:
    """Validate a raw YAML entry against the `SubscriptionEntry` discriminated
    union and return a plain dict. ``extra="forbid"`` on every schema rejects
    unknown keys (top-level misplacements + cross-type `type_attrs` fields)
    automatically.

    The legacy ``fetch_tiers`` key is rejected ahead of the adapter so the
    migration message stays actionable instead of the generic
    "Extra inputs are not permitted".
    """
    if isinstance(raw, dict) and "fetch_tiers" in raw:
        raise ValueError(
            f"subscriptions.yaml[{key!r}]: 'fetch_tiers' is no longer a "
            "subscription field — fetch tier dispatch is owned by the "
            "orchestrator via URL-kind. Remove the key."
        )
    try:
        model = _ENTRY_ADAPTER.validate_python(raw)
    except ValidationError as exc:
        msg = "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        )
        raise ValueError(f"subscriptions.yaml[{key!r}]: {msg}") from exc
    # Callers do dict access (`cfg["type"]`, `cfg["type_attrs"]["query"]`),
    # so emit a dict not a model. `exclude_none=True` keeps optional-unset
    # fields out of the dict so `.get(key, default)` semantics stay intact.
    return model.model_dump(mode="python", by_alias=False, exclude_none=True)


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
        ``youtube_playlist``. ``kp_queue`` takes no required ``type_attrs``
        — the cache path lives in ``settings.kp_queue_db_path``.
      - ``label`` and ``speech_aliases`` are required.

    Fetch tier dispatch is no longer a YAML concern — the orchestrator's
    ``_TIERS_BY_URL_KIND`` is the single source of truth. The validator
    actively rejects a legacy ``fetch_tiers`` key so stale configs surface
    fast instead of silently being ignored.

    Misconfigured entries raise ValueError at load time so the agent fails
    fast at startup rather than dispatching incorrectly later.

    Schema contract: every top-level key MUST be declared on `_BaseEntry`
    and every `type_attrs` key on its `_*Attrs` model (`extra="forbid"`
    rejects unknown fields at boot). Adding a new optional yaml field
    (e.g. `category`, `cohort`) means adding it to the relevant pydantic
    model — pass-through-on-unknown is no longer supported.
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
def load_stt_rewrites() -> list[dict[str, Any]]:
    """Return the parsed config/stt_rewrites.yaml as a list of rules.

    Symmetric to ``load_speech_replacements`` — same shape, opposite
    direction: speech rules normalise *output* before TTS; STT rewrites
    normalise *input* after STT so the LLM (and help/stop bypass matchers)
    see canonical text. An empty file is valid and returns ``[]``; a
    malformed file (not a list) raises ValueError so misconfiguration
    surfaces fast.
    """
    path = settings.paths.stt_rewrites_yaml
    raw = _load_yaml(path)
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"stt_rewrites.yaml at {path} must be a list of rules")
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
