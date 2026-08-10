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


class TestGpt5ReasoningEffort:
    """GPT-5.x on /v1/chat/completions rejects `tools` (which
    `with_structured_output` sends) and any non-default `temperature`
    unless `reasoning_effort="none"` rides along — verified live against
    gpt-5.6-luna: `temperature:0` alone returns `Unsupported value:
    'temperature' does not support 0 with this model`, and `tools` with no
    effort returns `Function tools with reasoning_effort are not supported
    ... in /v1/chat/completions`. Both succeed with effort `none`."""

    _GPT5_CONFIG = {
        "sub_agent_primary": {"model": "gpt-5.6-luna", "provider": "openai"},
        "sub_agent_fallback": {
            "model": "gemma4:31b-cloud",
            "base_url": "https://ollama.com/v1",
            "provider": "ollama",
        },
    }

    def _chain(self):
        from core import config_loaders

        config_loaders.load_models.cache_clear()
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value=self._GPT5_CONFIG),
        ):
            return build_sub_agent_chain()

    def test_gpt5_backend_gets_reasoning_effort_none(self):
        assert self._chain()[0].model.reasoning_effort == "none"

    def test_non_gpt5_backend_does_not_get_reasoning_effort(self):
        assert self._chain()[1].model.reasoning_effort is None


class TestResponsesApiBackend:
    """A backend opts into the Responses API by declaring `reasoning_effort`
    in config/models.yaml — the same key the voice loop uses. The Responses
    API rejects `temperature` at any effort above "none", so the sub-agent's
    default must not be sent."""

    _CFG = {
        "sub_agent_primary": {
            "model": "gpt-5.6-luna",
            "provider": "openai",
            "reasoning_effort": "low",
        },
    }

    def _entry(self):
        from core import config_loaders

        config_loaders.load_models.cache_clear()
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value=self._CFG),
        ):
            return build_sub_agent_chain()[0]

    def test_uses_responses_api(self):
        assert self._entry().model.use_responses_api is True

    def test_passes_reasoning_effort(self):
        assert self._entry().model.reasoning_effort == "low"

    def test_omits_temperature(self):
        assert self._entry().model.temperature is None


class TestNoChainConfigured:
    def test_sub_agent_chain_raises_when_no_keys(self):
        with (
            patch("core.llm.chains.settings", _make_mock_settings()),
            patch("core.llm.chains.load_models", return_value={}),
        ):
            with pytest.raises(RuntimeError, match="No LLM configured"):
                build_sub_agent_chain()
