"""Tests for the LLM fallback factory."""

from unittest.mock import MagicMock, patch

from livekit.agents.llm import FallbackAdapter


def _make_mock_settings() -> MagicMock:
    """Return a mock settings object with non-empty API keys."""
    s = MagicMock()
    s.llm_primary_model = "qwen3.5"
    s.llm_primary_base_url = "https://ollama.com/v1"
    s.ollama_api_key = "test-ollama-key"
    s.llm_groq_model = "llama-3.3-70b-versatile"
    s.groq_api_key = "test-groq-key"
    s.llm_fallback_model = "gpt-4.1-mini"
    s.llm_fallback_base_url = ""
    s.openai_api_key = "test-openai-key"
    s.llm_fallback_timeout = 10.0
    return s


class TestLLMFactory:
    def test_build_agent_llm_returns_fallback_adapter(self):
        with patch("agent.llm_factory.settings", _make_mock_settings()):
            from agent.llm_factory import build_agent_llm

            adapter = build_agent_llm()
        assert isinstance(adapter, FallbackAdapter)

    def test_build_agent_llm_has_three_llms(self):
        with patch("agent.llm_factory.settings", _make_mock_settings()):
            from agent.llm_factory import build_agent_llm

            adapter = build_agent_llm()
        assert len(adapter._llm_instances) == 3

    def test_build_summary_llm_returns_fallback_adapter(self):
        with patch("agent.llm_factory.settings", _make_mock_settings()):
            from agent.llm_factory import build_summary_llm

            adapter = build_summary_llm()
        assert isinstance(adapter, FallbackAdapter)

    def test_build_summary_llm_has_three_llms(self):
        with patch("agent.llm_factory.settings", _make_mock_settings()):
            from agent.llm_factory import build_summary_llm

            adapter = build_summary_llm()
        assert len(adapter._llm_instances) == 3
