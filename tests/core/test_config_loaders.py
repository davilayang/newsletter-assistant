"""Tests for core.config_loaders.load_subscriptions — schema validation.

Exercises the validator via the public `load_subscriptions()` entry point
rather than the private `_validate_entry` helper, so the test contract is
the public API rather than an internal symbol.
"""

from unittest.mock import patch

import pytest

from core.config_loaders import load_subscriptions

_MINIMAL_VALID = {
    "type": "email_listing",
    "label": "Test",
    "speech_aliases": ["test"],
    "type_attrs": {"query": "from:test@example.com"},
}


@pytest.fixture(autouse=True)
def _clear_subscription_cache():
    """`load_subscriptions` is `@functools.cache`'d — clear before and after
    each test so patched `_load_yaml` returns are observed."""
    load_subscriptions.cache_clear()
    yield
    load_subscriptions.cache_clear()


def _load_with(raw: dict) -> dict:
    """Patch `_load_yaml` so `load_subscriptions()` parses *raw* instead of
    the real `config/subscriptions.yaml`. Returns the loader's output."""
    with patch("core.config_loaders._load_yaml", return_value=raw):
        return load_subscriptions()


# ---------------------------------------------------------------------------
# Schema rejection — legacy `fetch_tiers` key (upgrade-path guard)
# ---------------------------------------------------------------------------


def test_accepts_minimal_modern_config() -> None:
    """Sanity check: a config with no fetch_tiers passes."""
    result = _load_with({"test": _MINIMAL_VALID})
    assert result["test"]["type"] == "email_listing"
    assert "fetch_tiers" not in result["test"]


def test_rejects_legacy_fetch_tiers_key() -> None:
    """A stale `fetch_tiers` carried over from <0.25.0 must fail loudly
    with an actionable message — the orchestrator owns dispatch now and
    silently ignoring a YAML override would mask user intent."""
    stale = {"test": {**_MINIMAL_VALID, "fetch_tiers": ["jina"]}}
    with pytest.raises(ValueError) as ei:
        _load_with(stale)
    msg = str(ei.value)
    assert "fetch_tiers" in msg
    assert "no longer a subscription field" in msg
    assert "Remove the key" in msg
    assert "subscriptions.yaml['test']" in msg


# ---------------------------------------------------------------------------
# default_author field
# ---------------------------------------------------------------------------


def test_accepts_default_author() -> None:
    result = _load_with(
        {"test": {**_MINIMAL_VALID, "default_author": "DeepLearning.AI"}}
    )
    assert result["test"]["default_author"] == "DeepLearning.AI"


def test_default_author_absent_gives_empty_string_via_get() -> None:
    result = _load_with({"test": _MINIMAL_VALID})
    assert result["test"].get("default_author", "") == ""


def test_rejects_non_string_default_author() -> None:
    with pytest.raises(ValueError) as ei:
        _load_with({"test": {**_MINIMAL_VALID, "default_author": 123}})
    msg = str(ei.value)
    assert "default_author" in msg
    assert "subscriptions.yaml['test']" in msg
