# src/agent/llm_factory.py
# Factory functions for building LLM fallback chains.

from pathlib import Path
from typing import Any

import yaml

from core.config import settings
from livekit.agents.llm import FallbackAdapter
from livekit.plugins import groq, openai

_CONFIG_DIR = Path(__file__).parents[4] / "config"


def _load_model_config() -> dict[str, Any]:
    """Load LLM fallback chain config from config/models.yaml."""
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

    if provider == "groq":
        llm = groq.LLM(model=model, api_key=api_key, **kwargs)
    else:
        extra: dict[str, Any] = {}
        if base_url:
            extra["base_url"] = base_url
        if provider == "ollama":
            extra["extra_body"] = {"think": False, "num_ctx": cfg.get("num_ctx", 8192)}
        if cfg.get("extra_body"):
            extra.setdefault("extra_body", {}).update(cfg["extra_body"])
        llm = openai.LLM(model=model, api_key=api_key, **extra, **kwargs)

    llm._label = f"{provider}/{model}"
    return llm


def build_agent_llm() -> FallbackAdapter:
    """Build a FallbackAdapter: primary -> secondary -> fallback.

    Returns:
        A FallbackAdapter wrapping LLM backends in priority order.
    """
    return FallbackAdapter(
        llm=[
            _build_llm(model_config["primary"]),
            _build_llm(model_config["secondary"]),
            _build_llm(model_config["fallback"]),
        ],
        attempt_timeout=model_config.get("attempt_timeout", 10.0),
        max_retry_per_llm=1,
    )


def build_summary_llm() -> FallbackAdapter:
    """Build a FallbackAdapter for session summary generation.

    Returns:
        A FallbackAdapter: primary -> OpenAI mini -> OpenAI nano.
    """
    _summary_kwargs: dict[str, Any] = dict(temperature=0.7, max_completion_tokens=500)
    return FallbackAdapter(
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
