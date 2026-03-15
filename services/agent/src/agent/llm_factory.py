# src/agent/llm_factory.py
# Factory functions for building LLM fallback chains.

from typing import Any

from core.config import settings
from livekit.agents.llm import FallbackAdapter
from livekit.plugins import groq, openai

_COMMON_KWARGS: dict[str, Any] = dict(
    temperature=0.7,
    max_completion_tokens=512,
    parallel_tool_calls=False,
)


def build_agent_llm() -> FallbackAdapter:
    """Build a FallbackAdapter: Ollama -> Groq -> OpenAI.

    Returns:
        A FallbackAdapter wrapping three LLM backends in priority order.
    """
    primary = openai.LLM(
        model=settings.llm_primary_model,
        base_url=settings.llm_primary_base_url,
        api_key=settings.ollama_api_key,
        **_COMMON_KWARGS,
    )
    secondary = groq.LLM(
        model=settings.llm_groq_model,
        api_key=settings.groq_api_key,
        **_COMMON_KWARGS,
    )
    tertiary = openai.LLM(
        model=settings.llm_fallback_model,
        **(
            {"base_url": settings.llm_fallback_base_url}
            if settings.llm_fallback_base_url
            else {}
        ),
        api_key=settings.openai_api_key,
        **_COMMON_KWARGS,
    )
    return FallbackAdapter(
        llm=[primary, secondary, tertiary],
        attempt_timeout=settings.llm_fallback_timeout,
        max_retry_per_llm=1,
    )


def build_summary_llm() -> FallbackAdapter:
    """Build a lighter FallbackAdapter for session summary generation.

    Returns:
        A FallbackAdapter wrapping two OpenAI models in priority order.
    """
    primary = openai.LLM(model="gpt-4.1-mini")
    fallback = openai.LLM(model="gpt-4.1-nano")
    return FallbackAdapter(
        llm=[primary, fallback],
        attempt_timeout=15.0,
    )
