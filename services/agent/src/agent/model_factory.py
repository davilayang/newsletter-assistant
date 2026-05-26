# src/agent/model_factory.py
# Factory functions for building LLM and TTS fallback chains.

import logging
import os

from typing import Any

from core.config import settings
from core.config_loaders import load_models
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
    # Optional per-backend attempt timeout (seconds). Read by the livekit
    # FallbackAdapter used by `build_agent_llm` for the main voice loop —
    # NOT by `core.llm.call`, which has its own `ChainEntry.attempt_timeout`
    # field on the langchain-shaped chain it builds directly from models.yaml.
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


# `build_sub_agent_chain` and `build_intent_classifier_chain` used to
# live here. They moved into `packages/core/src/core/llm.py` when the
# single-turn primitive swapped from livekit-shaped to langchain-shaped
# chains — `core` is the right home now that it doesn't have to depend
# on livekit's chat protocol.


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
