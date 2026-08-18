"""Yes/no rubric judging for the eval surfaces.

The registry itself lives in `core.judges` — `core` must never import from
`eval`, and the runtime session scorers need the same declarations. This
module adds only the eval-side yes/no helper and its provider dispatch.
"""

import os

from typing import Any

from core.judges import JudgeSpec, resolve_judge

__all__ = ["JudgeSpec", "resolve_judge", "judge_yes_no"]


_SYSTEM = (
    "You are an evaluator. Given a model response and a yes/no question "
    "about it, answer with exactly one word: 'yes' or 'no'. No punctuation, "
    "no explanation."
)


def _first_word_is_yes(text: str) -> bool:
    """The judge is instructed to answer with exactly one word. Read that word
    rather than scanning the whole reply, so surrounding prose cannot flip it."""
    words = text.strip().lower().replace(".", " ").replace(",", " ").split()
    return bool(words) and words[0].startswith("y")


def _prompt(question: str, response_text: str) -> str:
    return (
        f"Model response:\n---\n{response_text}\n---\n\nQuestion: {question}\n\n"
        f"Answer (yes or no):"
    )


async def judge_yes_no(
    role: str, question: str, response_text: str, *, client: Any = None
) -> bool:
    """Ask the judge declared for `role` a yes/no question about `response_text`.

    Dispatches on the declared provider so call sites name a role rather than
    a model or an SDK. `client` is the network seam — injected in tests, built
    here otherwise.
    """
    spec = resolve_judge(role)
    if spec.provider == "anthropic":
        return await _judge_anthropic(spec, question, response_text, client=client)
    return await _judge_openai(spec, question, response_text, client=client)


async def _judge_openai(
    spec: JudgeSpec, question: str, response_text: str, *, client: Any = None
) -> bool:
    from core.llm.params import model_quirk_kwargs

    from eval._shared.eval_client import build_eval_client

    if client is None:
        client = build_eval_client(
            api_key=os.getenv("EVAL_API_KEY") or os.getenv("OPENAI_API_KEY"),
            base_url=os.getenv("EVAL_BASE_URL") or None,
        )
    resp = await client.chat.completions.create(
        model=spec.model,
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": _prompt(question, response_text)},
        ],
        temperature=0,
        **model_quirk_kwargs(spec.model),
    )
    return _first_word_is_yes(resp.choices[0].message.content or "")


async def _judge_anthropic(
    spec: JudgeSpec, question: str, response_text: str, *, client: Any = None
) -> bool:
    if client is None:
        from anthropic import AsyncAnthropic
        from core.config import settings

        client = AsyncAnthropic(api_key=settings.anthropic_api_key or "")
    resp = await client.messages.create(
        model=spec.model,
        max_tokens=8,
        system=_SYSTEM,
        messages=[{"role": "user", "content": _prompt(question, response_text)}],
    )
    # Two shapes to survive. A reasoning judge (claude-sonnet-5) emits a
    # thinking block before its answer, so content[0] is not the text. And a
    # judge may emit a preamble text block before the verdict one — so take the
    # LAST text block, and read its first word: a substring scan for "yes"
    # would invert the verdict on a preamble like "whether the answer is yes".
    blocks = [b.text for b in resp.content if getattr(b, "text", None)]
    return _first_word_is_yes(blocks[-1] if blocks else "")
