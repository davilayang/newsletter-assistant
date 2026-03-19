# src/agent/model_factory.py
# Factory functions for building LLM and TTS fallback chains.

import os

from pathlib import Path
from typing import Any

import yaml

from core.config import settings
from livekit.agents.llm import FallbackAdapter as LLMFallbackAdapter
from livekit.agents.tts import FallbackAdapter as TTSFallbackAdapter
from livekit.plugins import groq, openai

_CONFIG_DIR = Path(__file__).parents[4] / "config"


def _load_model_config() -> dict[str, Any]:
    """Load model config from config/models.yaml."""
    with (_CONFIG_DIR / "models.yaml").open() as f:
        return yaml.safe_load(f)


model_config = _load_model_config()

_COMMON_KWARGS: dict[str, Any] = dict(
    temperature=0.7,
    max_completion_tokens=512,
    parallel_tool_calls=False,
)

# Provider → API key mapping
_API_KEYS: dict[str, str] = {
    "ollama": settings.ollama_api_key,
    "groq": settings.groq_api_key,
    "openai": settings.openai_api_key,
}


def _build_llm(
    cfg: dict[str, Any], extra_kwargs: dict[str, Any] | None = None
) -> openai.LLM | groq.LLM:
    """Build a single LLM backend from a config dict."""
    provider = cfg["provider"]
    model = cfg["model"]
    base_url = cfg.get("base_url", "")
    api_key = _API_KEYS.get(provider, "")
    kwargs = extra_kwargs or _COMMON_KWARGS

    llm: openai.LLM | groq.LLM
    if provider == "groq":
        llm = groq.LLM(model=model, api_key=api_key, **kwargs)
    else:
        extra: dict[str, Any] = {}
        if base_url:
            extra["base_url"] = base_url
        llm = openai.LLM(model=model, api_key=api_key, **extra, **kwargs)

    llm._label = f"{provider}/{model}"
    return llm


def build_agent_llm() -> LLMFallbackAdapter:
    """Build a FallbackAdapter: primary -> secondary -> fallback."""
    return LLMFallbackAdapter(
        llm=[
            _build_llm(model_config["primary"]),
            _build_llm(model_config["secondary"]),
            _build_llm(model_config["fallback"]),
        ],
        attempt_timeout=model_config.get("attempt_timeout", 10.0),
        max_retry_per_llm=1,
    )


def build_summary_llm() -> LLMFallbackAdapter:
    """Build a FallbackAdapter for session summary generation."""
    _summary_kwargs: dict[str, Any] = dict(temperature=0.7, max_completion_tokens=500)
    return LLMFallbackAdapter(
        llm=[
            _build_llm(model_config["primary"], extra_kwargs=_summary_kwargs),
            _build_llm(
                {"model": "gpt-4.1-mini", "provider": "openai"},
                extra_kwargs=_summary_kwargs,
            ),
            _build_llm(
                {"model": "gpt-4.1-nano", "provider": "openai"},
                extra_kwargs=_summary_kwargs,
            ),
        ],
        attempt_timeout=15.0,
    )


def build_agent_tts() -> TTSFallbackAdapter:
    """Build a TTS FallbackAdapter: Kokoro -> OpenAI."""
    tts_cfg = model_config.get("tts", {})
    tts_fb = model_config.get("tts_fallback", {})
    tts_url: str = os.environ.get("TTS_BASE_URL") or tts_cfg.get("base_url", "")

    primary = openai.TTS(
        model=tts_cfg.get("model", "gpt-4o-mini-tts"),
        voice=tts_cfg.get("voice", "nova"),
        base_url=tts_url or None,  # type: ignore[arg-type]
    )
    fallback = openai.TTS(
        model=tts_fb.get("model", "gpt-4o-mini-tts"),
        voice=tts_fb.get("voice", "nova"),
    )

    return TTSFallbackAdapter([primary, fallback])
