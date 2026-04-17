"""Tests for the LLM fallback factory."""

from unittest.mock import MagicMock, patch

from livekit.agents.llm import FallbackAdapter

_MOCK_MODEL_CONFIG = {
    "primary": {
        "model": "qwen3.5",
        "base_url": "https://ollama.com/v1",
        "provider": "ollama",
    },
    "secondary": {
        "model": "llama-3.3-70b-versatile",
        "provider": "groq",
    },
    "fallback": {
        "model": "gpt-4.1-mini",
        "base_url": "",
        "provider": "openai",
    },
    "attempt_timeout": 10.0,
    "sub_agent_primary": {
        "model": "gpt-4.1-mini",
        "provider": "openai",
    },
    "sub_agent_fallback": {
        "model": "gpt-4.1-nano",
        "provider": "openai",
    },
}


def _make_mock_settings() -> MagicMock:
    """Return a mock settings object with non-empty API keys."""
    s = MagicMock()
    s.ollama_api_key = "test-ollama-key"
    s.groq_api_key = "test-groq-key"
    s.openai_api_key = "test-openai-key"
    return s


def _patches():
    return (
        patch("agent.model_factory.settings", _make_mock_settings()),
        patch("agent.model_factory.model_config", _MOCK_MODEL_CONFIG),
    )


class TestLLMFactory:
    def test_build_agent_llm_returns_fallback_adapter(self):
        p1, p2 = _patches()
        with p1, p2:
            from agent.model_factory import build_agent_llm

            adapter = build_agent_llm()
        assert isinstance(adapter, FallbackAdapter)

    def test_build_agent_llm_has_three_llms(self):
        p1, p2 = _patches()
        with p1, p2:
            from agent.model_factory import build_agent_llm

            adapter = build_agent_llm()
        assert len(adapter._llm_instances) == 3

    def test_build_sub_agent_llm_returns_fallback_adapter(self):
        p1, p2 = _patches()
        with p1, p2:
            from agent.model_factory import build_sub_agent_llm

            adapter = build_sub_agent_llm()
        assert isinstance(adapter, FallbackAdapter)

    def test_build_sub_agent_llm_has_configured_chain(self):
        """Sub-agent chain reads from models.yaml config."""
        p1, p2 = _patches()
        with p1, p2:
            from agent.model_factory import build_sub_agent_llm

            adapter = build_sub_agent_llm()
        assert len(adapter._llm_instances) == 2
