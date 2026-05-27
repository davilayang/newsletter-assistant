# src/core/llm/chains.py
# Chain factories reading config/models.yaml. Live in core (not
# agent.model_factory) so callers from any package share one source
# of truth. Today every provider in models.yaml speaks OpenAI-compat,
# so `ChatOpenAI(base_url=…)` covers both OpenAI and Ollama Cloud.

import logging

from collections.abc import Sequence
from typing import Any, Final

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from core.config import settings
from core.config_loaders import load_models

from .types import ChainEntry

logger = logging.getLogger(__name__)

_SUB_AGENT_CHAIN_KEYS: Final[tuple[str, ...]] = (
    "sub_agent_primary",
    "sub_agent_fallback",
)
_INTENT_CLASSIFIER_CHAIN_KEYS: Final[tuple[str, ...]] = (
    "intent_classifier_primary",
    "intent_classifier_fallback",
)


def _resolve_api_key(provider: str) -> str:
    """Returns "" when the env var is unset, so `_build_chat_model` falls
    through to `OPENAI_API_KEY` from the process environment. Logged
    at info because a misconfigured `.env` looks "working" locally
    otherwise (the shell has the key exported)."""
    key = {
        "openai": settings.openai_api_key,
        "ollama": settings.ollama_api_key,
        "groq": settings.groq_api_key,
    }.get(provider, "")
    if not key:
        logger.info(
            "llm: no api_key in settings for provider=%s; ChatOpenAI will "
            "fall through to env (OPENAI_API_KEY)",
            provider,
        )
    return key


def _build_chat_model(
    cfg: dict[str, Any], *, temperature: float, max_tokens: int
) -> ChainEntry:
    provider = cfg["provider"]
    model = cfg["model"]
    base_url = cfg.get("base_url") or None
    api_key = _resolve_api_key(provider)

    chat = ChatOpenAI(
        model=model,
        api_key=SecretStr(api_key) if api_key else None,
        base_url=base_url,
        temperature=temperature,
        max_completion_tokens=max_tokens,
    )
    return ChainEntry(
        model=chat,
        label=f"{provider}/{model}",
        attempt_timeout=float(cfg.get("attempt_timeout", 60.0)),
    )


def _build_chain(
    keys: Sequence[str], *, temperature: float, max_tokens: int
) -> list[ChainEntry]:
    cfg = load_models()
    chain_cfgs = [cfg[k] for k in keys if k in cfg]
    if not chain_cfgs:
        raise RuntimeError(
            f"No LLM configured for {tuple(keys)} in config/models.yaml."
        )
    return [
        _build_chat_model(c, temperature=temperature, max_tokens=max_tokens)
        for c in chain_cfgs
    ]


def build_sub_agent_chain(
    temperature: float = 0.3, max_completion_tokens: int = 1500
) -> list[ChainEntry]:
    """Default chain for content extraction, ask_about_content, and
    background regen — long timeouts sized for article-length inputs."""
    return _build_chain(
        _SUB_AGENT_CHAIN_KEYS,
        temperature=temperature,
        max_tokens=max_completion_tokens,
    )


def build_intent_classifier_chain(
    temperature: float = 0.0, max_completion_tokens: int = 10
) -> list[ChainEntry]:
    """Per-turn classifier chain. Primary timeout is tight so Ollama
    Cloud tail latency doesn't bleed into user-felt response time.
    Falls through to sub-agent chain when the dedicated keys are
    missing — keeps older config/models.yaml files working."""
    cfg = load_models()
    if not any(k in cfg for k in _INTENT_CLASSIFIER_CHAIN_KEYS):
        logger.warning(
            "intent_classifier_primary/fallback missing from models.yaml; "
            "falling back to sub-agent chain (20s/60s timeouts). Add the "
            "`intent_classifier_*` block to restore the 3s budget."
        )
        return build_sub_agent_chain(
            temperature=temperature, max_completion_tokens=max_completion_tokens
        )
    return _build_chain(
        _INTENT_CLASSIFIER_CHAIN_KEYS,
        temperature=temperature,
        max_tokens=max_completion_tokens,
    )
