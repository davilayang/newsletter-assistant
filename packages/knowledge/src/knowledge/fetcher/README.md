# Fetcher tiers

Reference for adding or modifying a fetcher tier. The package-level
[`packages/knowledge/README.md`](../../../README.md) covers the higher-level
flow ("how does `fetch_and_cache` work"); this file is the precise contract
a tier must satisfy.

## Contract

Every tier is a `Callable[[str], FetchResult]` — URL in, `FetchResult` out:

```python
def fetch(url: str) -> FetchResult: ...
```

`FetchResult` (`data_models.py`) carries `content`, `title`, `author`,
`content_date`, `error`. On miss/failure return `FetchResult(error="…")` —
**never raise**. The orchestrator has a safety-net `except Exception` that
turns leaked exceptions into `FetchResult(error=…)`, but tiers should be
the source of truth for their own error shape.

The orchestrator walks tiers in order and stops on the first non-empty
`content`. A tier returning `FetchResult(error=…)` is signalling "skip me,
try the next one."

## Registration

Adding a new tier requires three edits in lockstep:

1. **Tier name** in `core.config_loaders.TierName` (`Literal[…]`)
2. **Fetcher binding** in `orchestrator._TIER_FETCHERS: dict[TierName, Callable[[str], FetchResult]]`
3. **Module-load `assert`** at the bottom of step 2 catches drift between the two

If the new tier needs configured state (API key, file path), also:

4. **Availability gate** in `orchestrator._is_tier_available(name)` — return
   `False` when the required setting is empty. The orchestrator silently
   drops unavailable tiers from any chain they appear in (same pattern
   today for `rapidapi`, `tavily`, `facebook_scraper_*`).

## Configuration

Tiers read from `core.config.settings`, **not from per-call args**. The
tier dispatch signature is fixed at `(url) -> FetchResult` so every tier
plugs into the orchestrator uniformly. Settings-driven config is the same
pattern across `rapidapi` (API key), `tavily` (API key), `kp_queue_cache`
(file path).

When the setting is path-backed, prefer validating at boot via a
`pydantic.field_validator` on `Settings` so a typo surfaces at startup
instead of as a silent tier-drop at request time. See
`core.config.Settings._validate_sibling_data_dir` for the pattern.

## URL-kind routing vs source-specific prepend

Tiers reach a chain one of two ways:

**1. URL-kind default** — `_TIERS_BY_URL_KIND` maps `youtube`/`podcast`/
`medium`/`arxiv`/`pdf`/`facebook`/`web` → ordered tier list. Used by all
ad-hoc fetches and by subscription drilldowns. To add a tier to a URL-kind
chain, edit the dict.

**2. Source-specific prepend** — a subscription source can prepend extra
tiers via its `SourceHandler.prefix_tiers(url)` hook
(`services/agent/src/agent/subscriptions/_handlers.py`). The tool layer
composes `[*handler.prefix_tiers(url), *tiers_for_url(url)]`. Use this
when a tier should fire **only for one subscription type** — e.g.
`kp_queue_cache` reads kp's local extraction cache and would return the
wrong shape for non-kp_queue drilldowns, so it never lives in
`_TIERS_BY_URL_KIND`.

## Worked example — `kp_queue_cache`

Implementation in [`kp_queue.py`](./kp_queue.py); the tier is registered
in `orchestrator._TIER_FETCHERS` and gated by
`_is_tier_available("kp_queue_cache")` via `settings.kp_queue_db_path`.
The matching source-handler at `agent/subscriptions/_handlers.py` decides
**when** to prepend it to a fetch chain.

- **Contract surface:** standard `fetch(url) -> FetchResult`. Returns
  `FetchResult(content=raw_content, title=extracted_title)` when kp has
  extracted the URL; `FetchResult(error="not in kp queue cache")` otherwise.
- **Configuration:** reads `settings.kp_queue_db_path` (a property
  derived from `settings.sibling_data_dir / "queue.db"`); pydantic boot
  validator (`Settings._validate_sibling_data_dir`) asserts `queue.db`
  exists inside the directory when `SIBLING_DATA_DIR` is set.
- **Availability:** `_is_tier_available` returns `bool(settings.kp_queue_db_path)`.
  Unset env → orchestrator drops it from any chain.
- **Source-specific prepend:** `_KpQueueHandler.prefix_tiers` returns
  `["kp_queue_cache"]`, so only `kp_queue` drilldowns get the cache
  short-circuit.

## Checklist for adding a tier

- [ ] Add tier name to `core.config_loaders.TierName` Literal
- [ ] Bind it in `orchestrator._TIER_FETCHERS` (drift `assert` will fail
      module-load if the two go out of sync)
- [ ] If env-gated: add a branch to `_is_tier_available` + a setting field
      on `core.config.Settings` (with `field_validator` for path/key
      sanity checks)
- [ ] Either add to `_TIERS_BY_URL_KIND` (URL-kind default) or expose via
      `SourceHandler.prefix_tiers` (source-specific prepend) — usually
      not both
- [ ] Tests under `tests/knowledge/test_fetcher_*.py` — exercise hit,
      miss, and unavailable-config paths
- [ ] `.env.example` entry if the tier introduces a new env var
- [ ] If the tier returns a non-raw shape (Topic Card markdown, JSON
      transcript, etc.) consider whether `ask_about_content` will still
      do the right thing against `content_md` — the kp_queue split
      (raw → `content_md`, Topic Card via `extract_override`) is the
      reference for that case.
