# core/prompts/__init__.py
# Public re-export surface for the prompt loader. Loader logic lives in
# `loader.py`; this module keeps the `__init__` empty of logic so the
# package follows the same shape as `core/llm` and `core/gmail` —
# `__init__.py` is either empty or a curated re-export, never code.

from .composers import (
    HOOK_ANCHOR_FALLBACKS,
    ResponsePolicy,
    compose_policy_message,
    compose_profile_card_message,
    compose_topic_card_message,
    select_response_policy,
)
from .loader import (
    PROMPT_LABELS,
    discover_labels,
    get_prompt,
    prompt_path,
    strip_design_notes,
)

__all__ = [
    "HOOK_ANCHOR_FALLBACKS",
    "PROMPT_LABELS",
    "ResponsePolicy",
    "compose_policy_message",
    "compose_profile_card_message",
    "compose_topic_card_message",
    "discover_labels",
    "get_prompt",
    "prompt_path",
    "select_response_policy",
    "strip_design_notes",
]
