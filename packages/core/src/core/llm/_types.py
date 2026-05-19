# src/core/llm/_types.py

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

    def metrics_suffix(self) -> str:
        """Compact metrics string for embedding in tool results."""
        parts = [f"model={self.model}"]
        if self.input_tokens is not None:
            parts.append(f"in={self.input_tokens}")
        if self.output_tokens is not None:
            parts.append(f"out={self.output_tokens}")
        parts.append(f"ms={self.duration_ms:.0f}")
        return f"[llm: {', '.join(parts)}]"


@dataclass
class ChainEntry:
    """One backend in a primary→fallback chain. Wraps a langchain
    `BaseChatModel` with the label + timeout the call loop needs, so
    we don't monkey-patch attrs onto pydantic-based ChatOpenAI."""

    model: BaseChatModel
    label: str
    attempt_timeout: float
