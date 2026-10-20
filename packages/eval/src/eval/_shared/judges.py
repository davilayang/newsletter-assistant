"""Yes/no rubric judging for the eval surfaces.

The registry itself lives in `core.judges` — `core` must never import from
`eval`, and the runtime session scorers need the same declarations. This
module adds only the eval-side yes/no helper and its provider dispatch.
"""

import os

from typing import Any

from core.judges import JudgeSpec, resolve_judge

__all__ = ["JudgeSpec", "JudgeDidNotAnswer", "resolve_judge", "judge_yes_no"]


class JudgeDidNotAnswer(RuntimeError):
    """The call produced no verdict — distinct from a verdict of "no".

    Reading an empty reply as "no" records a call that never answered as the
    answer, and every `expected: "no"` rubric then passes on it."""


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


def _verdict(text: str, *, model: str, detail: str) -> bool:
    """The judge's one-word answer, or a refusal to invent one."""
    if not text.strip():
        raise JudgeDidNotAnswer(f"{model} returned no verdict ({detail})")
    return _first_word_is_yes(text)


def pass_probability(
    answer: dict, *, expected: str | None = None, pass_on: list[str] | None = None
) -> float:
    """The chance a rubric passed, read from a Jev answer.

    A choice passes on the summed mass of its passing options, never on the top
    option alone, so a Noul and a choice are both read as one pass probability.
    """
    if answer["type"] == "choice":
        probs = answer["probabilities"]
        if abs(sum(probs.values()) - 1) > 0.02:
            raise JudgeDidNotAnswer(
                f"choice probabilities sum to {sum(probs.values())}"
            )
        missing = [o for o in pass_on or [] if o not in probs]
        if missing:
            raise JudgeDidNotAnswer(f"choice answer has no probability for {missing}")
        return sum(probs[o] for o in pass_on or [])
    p_yes = answer["noul"]
    return p_yes if expected == "yes" else 1 - p_yes


def _prompt(question: str, response_text: str, turns: str | None) -> str:
    context = (
        "Everything before the response (user and assistant turns, tool calls, "
        "tool results). Context only. Judge only the text under Model response."
        f"\n---\n{turns}\n---\n\n"
        if turns
        else ""
    )
    return (
        f"{context}Model response:\n---\n{response_text}\n---\n\n"
        f"Question: {question}\n\nAnswer (yes or no):"
    )


async def judge_yes_no(
    role: str,
    question: str,
    response_text: str,
    *,
    turns: str | None = None,
    client: Any = None,
) -> bool:
    """Ask the judge declared for `role` a yes/no question about `response_text`.

    Dispatches on the declared provider so call sites name a role rather than
    a model or an SDK. `turns`, when given, is everything that came before the
    response, shown above it; omit it and the judge sees the response alone.
    `client` is the network seam — injected in tests, built here otherwise.
    """
    spec = resolve_judge(role)
    prompt = _prompt(question, response_text, turns)
    if spec.provider == "anthropic":
        return await _judge_anthropic(spec, prompt, client=client)
    return await _judge_openai(spec, prompt, client=client)


async def _judge_openai(spec: JudgeSpec, prompt: str, *, client: Any = None) -> bool:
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
            {"role": "user", "content": prompt},
        ],
        temperature=0,
        **model_quirk_kwargs(spec.model),
    )
    choice = resp.choices[0]
    return _verdict(
        choice.message.content or "",
        model=spec.model,
        detail=f"finish_reason={getattr(choice, 'finish_reason', None)!r}",
    )


async def _judge_anthropic(spec: JudgeSpec, prompt: str, *, client: Any = None) -> bool:
    if client is None:
        from anthropic import AsyncAnthropic
        from core.config import settings

        client = AsyncAnthropic(api_key=settings.anthropic_api_key or "")
    resp = await client.messages.create(
        model=spec.model,
        max_tokens=1024,
        system=_SYSTEM,
        messages=[{"role": "user", "content": prompt}],
    )
    # Three shapes to survive, all seen on claude-sonnet-5. A thinking block
    # means content[0] is not the text; a preamble block before the verdict one
    # means a substring scan for "yes" would invert the answer — so take the
    # LAST text block and read its first word. And the whole max_tokens budget
    # can go on thinking, leaving no text block at all (it did at max_tokens=8).
    blocks = [b.text for b in resp.content if getattr(b, "text", None)]
    return _verdict(
        blocks[-1] if blocks else "",
        model=spec.model,
        detail=(
            f"stop_reason={getattr(resp, 'stop_reason', None)!r}, "
            f"blocks={[getattr(b, 'type', '?') for b in resp.content]}"
        ),
    )
