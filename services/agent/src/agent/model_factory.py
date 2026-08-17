# src/agent/model_factory.py
# Factory functions for building LLM and TTS fallback chains.

import logging
import os

from typing import Any

import httpx

from core.config import settings
from core.config_loaders import load_models
from core.llm.params import model_quirk_kwargs
from livekit.agents.llm import LLM
from livekit.agents.llm import FallbackAdapter as LLMFallbackAdapter
from livekit.agents.stt import STT
from livekit.agents.tts import FallbackAdapter as TTSFallbackAdapter
from livekit.plugins import assemblyai, groq, openai
from openai.types.shared import Reasoning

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
    "assemblyai": settings.assemblyai_api_key,
}


def _build_llm(
    cfg: dict[str, Any], extra_kwargs: dict[str, Any] | None = None
) -> LLM[Any]:
    """Build a single LLM backend from a config dict."""
    provider = cfg["provider"]
    model = cfg["model"]
    base_url = cfg.get("base_url", "")
    api_key = _API_KEYS.get(provider, "")
    kwargs = extra_kwargs or _COMMON_KWARGS

    llm: LLM[Any]
    if provider == "groq":
        llm = groq.LLM(model=model, api_key=api_key, **kwargs)
    elif effort := cfg.get("reasoning_effort"):
        # Responses API — LiveKit's recommended mode, and the only surface
        # where a reasoning model can call tools at all (Chat Completions
        # rejects a `tools` payload unless reasoning is off entirely). It also
        # forbids `temperature` at any effort above "none", so the voice
        # loop's default is dropped here rather than passed through.
        # `store` keeps the response server-side so the plugin can chain
        # `previous_response_id` and carry reasoning across tool hops; without
        # it the model re-derives its plan on every hop.
        extra = {"base_url": base_url} if base_url else {}
        # The Responses class names this `max_output_tokens`; Chat Completions
        # calls it `max_completion_tokens`. Forwarding the latter here raised
        # `TypeError: unexpected keyword argument` inside the job process and
        # crashed every session on connect — invisible to tests that patch the
        # plugin with a mock, since a mock accepts any kwarg.
        shared = {k: v for k, v in kwargs.items() if k != "temperature"}
        if "max_completion_tokens" in shared:
            shared["max_output_tokens"] = shared.pop("max_completion_tokens")
        llm = openai.responses.LLM(
            model=model,
            api_key=api_key,
            reasoning=Reasoning(effort=effort),
            store=cfg.get("store", True),
            # The plugin's default websocket transport fails against
            # api.openai.com — every call raised `APIConnectionError: failed to
            # generate LLM completion after 4 attempts`, while the identical
            # request over HTTP returned 200 with a normal text/event-stream.
            # Four silent retries is not survivable on a voice turn.
            use_websocket=False,
            **extra,
            **shared,
        )
    else:
        extra = dict(model_quirk_kwargs(model))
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

# STT providers `build_agent_stt` can construct. Groq stays supported so the
# previous backend is a one-line revert in config/models.yaml.
_STT_PROVIDERS = frozenset({"groq", "assemblyai"})


def build_llm_for(key: str = "primary") -> LLM[Any]:
    """Build one configured backend by its `config/models.yaml` key.

    Exists so the eval harness can exercise the same construction path
    production uses — same API surface, transport and kwargs — instead of
    assembling its own request. Evals want a single backend rather than
    `build_agent_llm`'s fallback chain, so a primary-backend failure surfaces
    as a failure instead of being silently answered by Ollama.
    """
    return _build_llm(model_config[key])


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


def build_agent_stt() -> STT:
    """Build the configured STT backend from the `stt` block in models.yaml.

    Returns the provider's STT directly instead of wrapping it in
    `stt.FallbackAdapter`. The adapter hardcodes `model` -> "FallbackAdapter"
    and `provider` -> "livekit", and LiveKit reads exactly those two
    properties off whatever is passed as `AgentSession(stt=...)` to attribute
    the per-utterance `user_turn` span — so wrapping a lone backend trades
    away the only record of which STT actually ran. Add a chain when there is
    a real second backend, give it a `vad` (the adapter raises without one for
    a non-streaming STT), and re-check span attribution at the same time.

    No VAD needed here: LiveKit's default `Agent.stt_node` method (not a span
    name) already wraps a non-streaming STT with the session's VAD.
    """
    cfg = model_config["stt"]
    provider = cfg["provider"]
    if provider not in _STT_PROVIDERS:
        raise ValueError(
            f"Unsupported STT provider {provider!r}; "
            f"supported: {', '.join(sorted(_STT_PROVIDERS))}"
        )
    # Forward api_key only when one is configured. The groq plugin resolves
    # `key if is_given(key) else os.environ.get("GROQ_API_KEY")` and raises
    # ValueError when that lands empty; `is_given` only rejects its NOT_GIVEN
    # sentinel, so an explicit "" (the Settings default when the var is unset)
    # counts as given and suppresses the plugin's own env lookup — turning a
    # deployment that only exports the env var into a construction error.
    api_key = _API_KEYS[provider]
    kwargs: dict[str, Any] = {"model": cfg["model"]}
    if api_key:
        kwargs["api_key"] = api_key
    if provider == "assemblyai":
        # Terms the transcriber is told to expect. Fixing a garbled
        # subscription name at the STT layer beats correcting it afterwards
        # with a regex in config/stt_rewrites.yaml.
        if keyterms := cfg.get("keyterms"):
            kwargs["keyterms_prompt"] = list(keyterms)
        return assemblyai.STT(**kwargs)
    return groq.STT(**kwargs)


# `build_sub_agent_chain` used to live here. It moved into
# `packages/core/src/core/llm.py` when the single-turn primitive swapped
# from livekit-shaped to langchain-shaped chains — `core` is the right
# home now that it doesn't have to depend on livekit's chat protocol.


# Health-check probe budget for the local TTS server. A live Kokoro
# responds in <100ms; anything past this is dead-tunnel territory and
# we'd rather skip the primary than pay the per-turn FallbackAdapter
# retry+switchover cost (observed: 3–6s TTFB outliers vs 1.0–1.5s on
# direct-to-OpenAI).
_TTS_HEALTH_TIMEOUT_S = 0.5


def _local_tts_alive(tts_url: str) -> bool:
    """Probe the local TTS server's voices endpoint.

    Returns True on HTTP 2xx within `_TTS_HEALTH_TIMEOUT_S`, False on any
    connection error, timeout, or non-2xx response. Called once at
    session start; subsequent sessions re-probe so a recovered Kokoro is
    picked up automatically.

    httpx's `timeout=` covers connect/read/write phases but NOT OS-level
    DNS resolve — a bogus hostname can stretch the probe to ~5s on macOS
    before httpx takes over. Not bounding that case here because (a) the
    observed regression this fix targets is fast-RST from a dead Kokoro
    upstream (~8ms, well inside budget), and (b) production points
    `TTS_BASE_URL` at the in-compose `kokoro-tts` service, where Docker's
    embedded DNS returns NXDOMAIN fast on a missing/restarting container
    rather than hanging.
    """
    if not tts_url:
        return False
    try:
        r = httpx.get(
            f"{tts_url.rstrip('/')}/audio/voices", timeout=_TTS_HEALTH_TIMEOUT_S
        )
        return r.is_success
    except (httpx.HTTPError, OSError):
        return False


def build_agent_tts() -> TTSFallbackAdapter:
    """Build a TTS FallbackAdapter: Kokoro -> OpenAI, skipping Kokoro when unreachable.

    When the local Kokoro server is dead (port not listening, tunnel
    forwarding to dead upstream, etc.), the FallbackAdapter would still
    attempt the primary on every TTS call, retrying once before
    switching — observed adding 3–6s to first-byte latency. A 0.5s
    startup probe lets us drop the primary entirely for the session,
    keeping the adapter shape so the existing per-call error handling
    still works if the OpenAI fallback ever throws.
    """
    tts_cfg = model_config["tts"]
    tts_fb = model_config["tts_fallback"]
    return _build_tts_chain(tts_cfg["voice"], tts_fb["voice"])


def build_coach_tts() -> TTSFallbackAdapter:
    """TTS chain for the apply-coaching AgentTask — its own voice as an
    audible mode-shift marker. Voice-only override via the `coach_voice`
    block in models.yaml; engines and fallback shape stay identical to the
    main chain. Unconfigured keys fall back to the main voices."""
    coach = model_config.get("coach_voice") or {}
    return _build_tts_chain(
        coach.get("kokoro") or model_config["tts"]["voice"],
        coach.get("openai") or model_config["tts_fallback"]["voice"],
    )


def _build_tts_chain(primary_voice: str, fallback_voice: str) -> TTSFallbackAdapter:
    tts_cfg = model_config["tts"]
    tts_fb = model_config["tts_fallback"]
    tts_url: str = os.environ.get("TTS_BASE_URL") or tts_cfg.get("base_url", "")
    # TODO: env var "TTS_BASE_URL" is deprecated, should check and then clean up

    fallback = openai.TTS(
        model=tts_fb["model"],
        voice=fallback_voice,
    )

    if tts_url and not _local_tts_alive(tts_url):
        logger.warning(
            "Local TTS server at %s is unreachable; using OpenAI %s as the sole "
            "backend for this session.",
            tts_url,
            tts_fb["model"],
        )
        return TTSFallbackAdapter([fallback])

    primary = openai.TTS(
        model=tts_cfg["model"],
        voice=primary_voice,
        base_url=tts_url or None,  # type: ignore[arg-type]
    )
    return TTSFallbackAdapter([primary, fallback])
