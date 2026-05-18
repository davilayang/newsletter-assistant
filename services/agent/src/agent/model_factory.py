# src/agent/model_factory.py
# Factory functions for building LLM and TTS fallback chains.

import logging
import os

from typing import Any

from core.config import settings
from core.registry import load_models
from livekit.agents.llm import LLM
from livekit.agents.llm import FallbackAdapter as LLMFallbackAdapter
from livekit.agents.tts import FallbackAdapter as TTSFallbackAdapter
from livekit.plugins import groq, openai

logger = logging.getLogger(__name__)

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
    # Optional per-backend attempt timeout (seconds). Read by sub_agent_call
    # to bound each chain attempt independently. Default falls back to the
    # caller's choice if the backend doesn't pin one.
    if "attempt_timeout" in cfg:
        setattr(llm, "_attempt_timeout", float(cfg["attempt_timeout"]))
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
_INTENT_CLASSIFIER_CHAIN_KEYS = (
    "intent_classifier_primary",
    "intent_classifier_fallback",
)


def build_sub_agent_chain(
    temperature: float = 0.3,
    max_completion_tokens: int = 1500,
) -> list[openai.LLM | groq.LLM]:
    """Sub-agent LLM chain (primary → fallback) with `_label` attrs preserved.

    Unlike the FallbackAdapter wrapper, this lets the caller record which
    backend actually answered.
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


def build_intent_classifier_chain(
    temperature: float = 0.0,
    max_completion_tokens: int = 10,
) -> list[openai.LLM | groq.LLM]:
    """Intent-classifier chain (primary → fallback). Fires per voice turn,
    so the primary is sized for low latency (short timeout, small output).

    Falls back to the sub-agent chain when no classifier-specific config
    is present — keeps older `config/models.yaml` files working.
    """
    kwargs: dict[str, Any] = dict(
        temperature=temperature, max_completion_tokens=max_completion_tokens
    )
    chain_cfgs = [
        model_config[k] for k in _INTENT_CLASSIFIER_CHAIN_KEYS if k in model_config
    ]
    if not chain_cfgs:
        # Backward-compat: fall through to sub-agent chain if classifier
        # block missing from models.yaml. Loud warning at startup so an
        # upgrade-code-but-forgot-config user sees the latency regression
        # before it bleeds into every voice turn — sub-agent timeouts
        # are sized for article extraction (20s/60s), not per-turn
        # classification.
        logger.warning(
            "intent_classifier_primary/fallback missing from models.yaml; "
            "falling back to sub-agent chain (20s/60s timeouts). Add the "
            "`intent_classifier_*` block to restore the 3s budget."
        )
        return build_sub_agent_chain(
            temperature=temperature, max_completion_tokens=max_completion_tokens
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
