"""Tests for core.registry._validate_entry — schema enforcement.

Covers only the new schema-rejection branch for the legacy `fetch_tiers`
field. The rest of the validator is exercised end-to-end via
`load_subscriptions()` whenever the project starts; this file targets the
upgrade-path failure mode that the PR removing `fetch_tiers` introduces.
"""

import pytest

from core.registry import _validate_entry

_MINIMAL_VALID = {
    "type": "email_listing",
    "label": "Test",
    "speech_aliases": ["test"],
    "type_attrs": {"query": "from:test@example.com"},
}


def test_validate_entry_accepts_minimal_modern_config() -> None:
    """Sanity check: a config with no fetch_tiers passes."""
    result = _validate_entry("test", _MINIMAL_VALID)
    assert result["type"] == "email_listing"
    assert "fetch_tiers" not in result


def test_validate_entry_rejects_legacy_fetch_tiers_key() -> None:
    """A stale `fetch_tiers` carried over from <0.25.0 must fail loudly
    with an actionable message — the orchestrator owns dispatch now and
    silently ignoring a YAML override would mask user intent."""
    stale = {**_MINIMAL_VALID, "fetch_tiers": ["jina"]}
    with pytest.raises(ValueError) as ei:
        _validate_entry("test", stale)
    msg = str(ei.value)
    assert "fetch_tiers" in msg
    assert "no longer a subscription field" in msg
    assert "Remove the key" in msg
    assert "subscriptions.yaml['test']" in msg
