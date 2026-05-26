# tests/core/test_llm_chain_factory.py
# Chain factories (`build_sub_agent_chain`, `build_intent_classifier_chain`)
# moved from `agent.model_factory` to `core.llm` when call() swapped to
# langchain — they read `config/models.yaml` directly and build
# langchain `ChatOpenAI` instances inside `ChainEntry` wrappers.

from unittest.mock import MagicMock, patch

import pytest

from core.llm import (
    ChainEntry,
    build_intent_classifier_chain,
    build_sub_agent_chain,
)

_MOCK_MODEL_CONFIG = {
    "sub_agent_primary": {
        "model": "gemma4:31b-cloud",
        "base_url": "https://ollama.com/v1",
        "provider": "ollama",
        "attempt_timeout": 20.0,
    },
    "sub_agent_fallback": {
        "model": "gpt-4.1-mini",
        "provider": "openai",
        "attempt_timeout": 60.0,
    },
    "intent_classifier_primary": {
        "model": "gpt-4.1-mini",
        "provider": "openai",
        "attempt_timeout": 3.0,
    },
    "intent_classifier_fallback": {
        "model": "gemma4:31b-cloud",
        "base_url": "https://ollama.com/v1",
        "provider": "ollama",
        "attempt_timeout": 10.0,
    },
}


def _make_mock_settings() -> MagicMock:
    s = MagicMock()
    s.ollama_api_key = "test-ollama-key"
    s.groq_api_key = "test-groq-key"
    s.openai_api_key = "test-openai-key"
    return s


def _patches():
    """Patch the config + key sources `core.llm`'s factories read at
    runtime. `load_models()` is functools.cached — clear before each test
    that pokes at it, otherwise a stale cached config bleeds in."""
    # core.llm doesn't import settings module-globally — it calls
    # `_resolve_api_key()` per invocation — so patching settings via
    # `core.config.settings` covers both `core.llm` and any other caller.
    from core import config_loaders

    config_loaders.load_models.cache_clear()
    return (
        patch("core.llm.chains.settings", _make_mock_settings()),
        patch("core.llm.chains.load_models", return_value=_MOCK_MODEL_CONFIG),
    )


class TestSubAgentChain:
    def test_returns_chain_entries(self):
        p1, p2 = _patches()
        with p1, p2:
            chain = build_sub_agent_chain()
        assert isinstance(chain, list)
        assert all(isinstance(e, ChainEntry) for e in chain)

    def test_labels_match_configured_provider_and_model(self):
        p1, p2 = _patches()
        with p1, p2:
            chain = build_sub_agent_chain()
        labels = [e.label for e in chain]
        assert labels == ["ollama/gemma4:31b-cloud", "openai/gpt-4.1-mini"]

    def test_attempt_timeout_carried_from_config(self):
        p1, p2 = _patches()
        with p1, p2:
            chain = build_sub_agent_chain()
        assert [e.attempt_timeout for e in chain] == [20.0, 60.0]


class TestIntentClassifierChain:
    def test_uses_dedicated_keys_when_present(self):
        p1, p2 = _patches()
        with p1, p2:
            chain = build_intent_classifier_chain()
        labels = [e.label for e in chain]
        assert labels == ["openai/gpt-4.1-mini", "ollama/gemma4:31b-cloud"]
        # The classifier-primary timeout is tight on purpose.
        assert chain[0].attempt_timeout == 3.0

    def test_falls_back_to_sub_agent_chain_when_classifier_keys_absent(self):
        """Backward-compat: an older models.yaml without
        intent_classifier_* should still produce a working chain (with a
        warning) by reusing sub_agent_*."""
        cfg = {
            k: v
            for k, v in _MOCK_MODEL_CONFIG.items()
            if not k.startswith("intent_classifier_")
        }
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value=cfg),
        ):
            chain = build_intent_classifier_chain()
        # Same as sub-agent chain.
        labels = [e.label for e in chain]
        assert labels == ["ollama/gemma4:31b-cloud", "openai/gpt-4.1-mini"]


class TestNoChainConfigured:
    def test_sub_agent_chain_raises_when_no_keys(self):
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value={}),
        ):
            with pytest.raises(RuntimeError, match="No LLM configured"):
                build_sub_agent_chain()
