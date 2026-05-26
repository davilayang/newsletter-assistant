# src/core/llm/types.py

from dataclasses import dataclass

from langchain_core.language_models.chat_models import BaseChatModel


@dataclass
class LLMCallResult:
    """Result from a single-turn LLM call, carrying text and metrics."""

    text: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: float


@dataclass
class ChainEntry:
    """One backend in a primary→fallback chain. Wraps a langchain
    `BaseChatModel` with the label + timeout the call loop needs, so
    we don't monkey-patch attrs onto pydantic-based ChatOpenAI."""

    model: BaseChatModel
    label: str
    attempt_timeout: float
