# tests/core/test_llm_chain_factory.py
# Chain factory `build_sub_agent_chain` lives in `core.llm` — reads
# `config/models.yaml` directly and builds langchain `ChatOpenAI`
# instances inside `ChainEntry` wrappers.

from unittest.mock import MagicMock, patch

import pytest

from core.llm import ChainEntry, build_sub_agent_chain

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


class TestNoChainConfigured:
    def test_sub_agent_chain_raises_when_no_keys(self):
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value={}),
        ):
            with pytest.raises(RuntimeError, match="No LLM configured"):
                build_sub_agent_chain()
