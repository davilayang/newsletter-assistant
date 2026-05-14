# src/agent/model_factory.py
# Factory functions for building LLM and TTS fallback chains.

import os

from typing import Any

from core.config import settings
from core.registry import load_models
from livekit.agents.llm import LLM
from livekit.agents.llm import FallbackAdapter as LLMFallbackAdapter
from livekit.agents.tts import FallbackAdapter as TTSFallbackAdapter
from livekit.plugins import groq, openai

model_config = load_models()

_COMMON_KWARGS: dict[str, Any] = dict(
    temperature=0.7,
    max_completion_tokens=1024,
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


_CHAIN_KEYS = ("primary", "secondary", "fallback")


def build_agent_llm() -> LLMFallbackAdapter:
    """Build a FallbackAdapter from configured LLM chain (primary -> ... -> fallback)."""
    llm_list: list[LLM[Any]] = [
        _build_llm(model_config[k]) for k in _CHAIN_KEYS if k in model_config
    ]
    return LLMFallbackAdapter(
        llm=llm_list,
        attempt_timeout=model_config.get("attempt_timeout", 10.0),
        max_retry_per_llm=1,
    )


_SUB_AGENT_CHAIN_KEYS = ("sub_agent_primary", "sub_agent_fallback")


def build_sub_agent_chain(
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
) -> list[openai.LLM | groq.LLM]:
    """Return the sub-agent LLM chain as a list — primary first, fallback last.

    Each LLM has ``_label`` set to ``"<provider>/<model>"`` so the caller can
    record which backend produced a given result. Unlike a ``FallbackAdapter``
    wrapper, this lets ``sub_agent_call`` orchestrate fallback manually and
    tag telemetry (``llm_events.model_label``, Langfuse observations) with the
    backend that actually answered — not the wrapper's class name.

    Reads from ``sub_agent_primary`` / ``sub_agent_fallback`` keys in
    models.yaml. Same temperature / max_completion_tokens applied to every
    backend in the chain.
    """
    kwargs: dict[str, Any] = dict(
        temperature=temperature, max_completion_tokens=max_completion_tokens
    )
    chain_cfgs = [model_config[k] for k in _SUB_AGENT_CHAIN_KEYS if k in model_config]
    if not chain_cfgs:
        raise RuntimeError(
            "No sub-agent LLM configured. Add sub_agent_primary and/or "
            "sub_agent_fallback to config/models.yaml."
        )
    return [_build_llm(cfg, extra_kwargs=kwargs) for cfg in chain_cfgs]


def build_agent_tts() -> TTSFallbackAdapter:
    """Build a TTS FallbackAdapter: Kokoro -> OpenAI."""
    tts_cfg = model_config["tts"]
    tts_fb = model_config["tts_fallback"]
    tts_url: str = os.environ.get("TTS_BASE_URL") or tts_cfg.get("base_url", "")
    # TODO: env var "TTS_BASE_URL" is deprecated, should check and then clean up

    primary = openai.TTS(
        model=tts_cfg["model"],
        voice=tts_cfg["voice"],
        base_url=tts_url or None,  # type: ignore[arg-type]
    )
    fallback = openai.TTS(
        model=tts_fb["model"],
        voice=tts_fb["voice"],
    )

    return TTSFallbackAdapter([primary, fallback])
