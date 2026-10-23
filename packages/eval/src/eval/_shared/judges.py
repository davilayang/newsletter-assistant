"""Yes/no rubric judging for the eval surfaces.

The registry itself lives in `core.judges` — `core` must never import from
`eval`, and the runtime session scorers need the same declarations. This
module adds only the eval-side yes/no helper and its provider dispatch.
"""

import json
import os

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.config_loaders import load_models
from core.judges import JudgeSpec, resolve_judge

__all__ = [
    "JudgeSpec",
    "JudgeDidNotAnswer",
    "resolve_judge",
    "judge_yes_no",
    "ask_jev",
    "pass_probability",
    "band_verdict",
    "Cascade",
    "resolve_cascade",
]


@dataclass(frozen=True)
class Cascade:
    """`single`: the last judge alone. `cascade`: the first judge, with its
    band (fail, pass) left to the last."""

    mode: str
    band: tuple[float, float] | None = None


def resolve_cascade(role: str) -> Cascade:
    """`EVAL_JUDGE_MODE` overrides the role's declared `mode` for one run."""
    node = (load_models().get("judges") or {}).get(role) or {}
    listed = node.get("judges") or []
    thresholds = (listed[0] if len(listed) > 1 else {}).get("thresholds")
    mode = os.getenv("EVAL_JUDGE_MODE") or node.get("mode", "single")
    if mode not in ("single", "cascade"):
        raise ValueError(
            f"judge role {role!r} has mode {mode!r}; expected single or cascade"
        )
    if mode == "cascade" and len(listed) > 2:
        raise ValueError(
            f"judge role {role!r} lists {len(listed)} judges; a cascade runs at "
            "most two judges: one that hands questions on, then the last"
        )
    if mode == "cascade" and not thresholds:
        raise ValueError(
            f"judge role {role!r} asks for a cascade, but its first judge has no "
            "`thresholds`"
        )
    band = (thresholds["fail"], thresholds["pass"]) if thresholds else None
    return Cascade(mode=mode, band=band)


class JudgeDidNotAnswer(RuntimeError):
    """The call produced no verdict — distinct from a verdict of "no".

    Reading an empty reply as "no" records a call that never answered as the
    answer, and every `expected: "no"` rubric then passes on it."""


_SYSTEM = (
    "You are an evaluator. Given a model response and a yes/no question about "
    "it, give your reasoning in one or two sentences, then answer yes or no."
)


def _answer_schema(answers: tuple[str, ...]) -> dict:
    """Reasoning before the answer, so the judge reasons before it decides; the
    answer is an enum, so it is one of `answers` or no answer at all."""
    return {
        "type": "object",
        "properties": {
            "reasoning": {"type": "string"},
            "answer": {"type": "string", "enum": list(answers)},
        },
        "required": ["reasoning", "answer"],
        "additionalProperties": False,
    }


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


def band_verdict(p_pass: float, *, band: tuple[float, float]) -> bool | None:
    """Pass at or above the upper cut, fail at or below the lower one; inside
    the band, None — the first judge decided nothing."""
    lo, hi = band
    if p_pass >= hi:
        return True
    if p_pass <= lo:
        return False
    return None


def _mark_generation(span: Any, model: str) -> None:
    """Make the span a Langfuse generation, so Langfuse can price it."""
    span.set_attribute("langfuse.observation.type", "generation")
    span.set_attribute("langfuse.observation.model.name", model)


def _record_usage(input_tokens: Any, output_tokens: Any) -> None:
    """Token usage on the current generation span; absent counts are zero."""
    from opentelemetry import trace as otel_trace

    otel_trace.get_current_span().set_attribute(
        "langfuse.observation.usage_details",
        json.dumps({"input": input_tokens or 0, "output": output_tokens or 0}),
    )


def _redact_jev_key(text: str) -> str:
    """`text` with the Jev API key removed: an error body or transport error
    can repeat the request's credential, and error text is kept on spans."""
    key = os.getenv("JEV_API_KEY")
    return text.replace(key, "[redacted]") if key else text


_JEV_URL = "https://api.typesafe.ai/v1/systemone"


async def ask_jev(
    spec: JudgeSpec, questions: dict, state: dict, *, client: Any = None
) -> dict:
    """One Jev request: every question in `questions` against one shared
    `state`. Returns Jev's answers keyed by question id.

    Traced as a `jev` span under the probe's trace, so a gate run shows what
    Jev was sent and what it answered beside the reply it judged."""
    from opentelemetry import trace as otel_trace

    body = {"model": spec.model, "state": state, "questions": questions}
    with otel_trace.get_tracer("newsletter-eval").start_as_current_span(
        "jev", record_exception=False
    ) as span:
        _mark_generation(span, spec.model)
        span.set_attribute("langfuse.observation.input", json.dumps(body))
        span.set_attribute("langfuse.observation.metadata.model", spec.model)
        try:
            answers = await _post_jev(spec, body, client=client)
        except JudgeDidNotAnswer as exc:
            span.set_attribute("langfuse.observation.metadata.error", str(exc))
            raise
        span.set_attribute("langfuse.observation.output", json.dumps(answers))
        return answers


async def _post_jev(spec: JudgeSpec, body: dict, *, client: Any = None) -> dict:
    import httpx

    questions = body["questions"]
    owned = client is None
    if owned:
        client = httpx.AsyncClient()
    try:
        resp = await client.post(
            _JEV_URL,
            json=body,
            headers={"Authorization": f"Bearer {os.getenv('JEV_API_KEY', '')}"},
            timeout=30,
        )
    except httpx.HTTPError as exc:
        raise JudgeDidNotAnswer(
            _redact_jev_key(f"{spec.model} {type(exc).__name__}: {exc}")
        ) from None
    finally:
        if owned:
            await client.aclose()
    if resp.status_code != 200:
        raise JudgeDidNotAnswer(
            f"{spec.model} HTTP {resp.status_code}: {_redact_jev_key(resp.text)[:300]}"
        )
    payload = resp.json()
    usage = payload.get("usage") or {}
    _record_usage(usage.get("input_tokens"), usage.get("output_tokens"))
    answers = payload.get("answers") or {}
    missing = [qid for qid in questions if qid not in answers]
    if missing:
        raise JudgeDidNotAnswer(f"{spec.model} returned no answer for {missing}")
    return answers


# A prompt sent as (shared, own): `shared` is the same for every question about
# one reply and is marked for caching; `own` is the question, after the marker.
Prompt = str | tuple[str, str]


def _prompt(
    question: str,
    response_text: str,
    turns: str | None,
    facts: Mapping[str, str] | None = None,
) -> str:
    return "".join(_prompt_parts(question, response_text, turns, facts))


def _prompt_parts(
    question: str,
    response_text: str,
    turns: str | None,
    facts: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """The prompt split where it stops being shared: the conversation, the facts
    and the reply lead, identical for every question about that reply; the
    question follows."""
    context = (
        "Everything before the response (user and assistant turns, tool calls, "
        "tool results). Context only. Judge only the text under Model response."
        f"\n---\n{turns}\n---\n\n"
        if turns
        else ""
    )
    if facts:
        listed = "\n".join(f"- {name}: {value}" for name, value in facts.items())
        context += f"Facts about the conversation:\n{listed}\n\n"
    return (
        f"{context}Model response:\n---\n{response_text}\n---\n\n",
        f"Question: {question}\n\nAnswer (yes or no):",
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
    spec = _text_judge(role)
    answer, _ = await _ask(
        spec,
        _SYSTEM,
        _prompt(question, response_text, turns),
        ("yes", "no"),
        client=client,
    )
    return answer == "yes"


_CHOICE_SYSTEM = (
    "You are an evaluator. Given a model response, a question about it and a "
    "list of options, give your reasoning in one or two sentences, then answer "
    "with one option key from the list."
)


async def judge_choice(
    role: str,
    question: str,
    options: dict[str, str],
    response_text: str,
    *,
    turns: str | None = None,
    client: Any = None,
) -> str:
    """Ask the judge declared for `role` to pick one of `options` (key ->
    meaning). Returns the key; anything that is not exactly one key is no
    answer, never the nearest option."""
    spec = _text_judge(role)
    listing = "\n".join(f"- {key}: {meaning}" for key, meaning in options.items())
    prompt = _prompt(question, response_text, turns).replace(
        "Answer (yes or no):", f"Options:\n{listing}\n\nAnswer (one option key):"
    )
    answer, _ = await _ask(spec, _CHOICE_SYSTEM, prompt, tuple(options), client=client)
    return answer


def _text_judge(role: str) -> JudgeSpec:
    spec = resolve_judge(role)
    if spec.provider == "typesafe":
        raise ValueError(
            f"judge for {role!r} is a typesafe model ({spec.model}); it answers "
            "with probabilities, not text, so it cannot take a text question"
        )
    return spec


async def _ask(
    spec: JudgeSpec,
    system: str,
    prompt: Prompt,
    answers: tuple[str, ...],
    *,
    client: Any = None,
) -> tuple[str, str]:
    """The judge's answer, one of `answers`, and its reasoning. A reply that is
    not that JSON raises JudgeDidNotAnswer: never a guessed answer.

    Traced as a `judge` span under the probe's trace, with the exact prompt the
    judge saw and the JSON it returned."""
    from opentelemetry import trace as otel_trace

    schema = _answer_schema(answers)
    with otel_trace.get_tracer("newsletter-eval").start_as_current_span(
        "judge"
    ) as span:
        _mark_generation(span, spec.model)
        span.set_attribute(
            "langfuse.observation.input",
            prompt if isinstance(prompt, str) else "".join(prompt),
        )
        span.set_attribute("langfuse.observation.metadata.model", spec.model)
        if spec.provider == "anthropic":
            text, detail = await _ask_anthropic(
                spec, system, prompt, schema, client=client
            )
        else:
            text, detail = await _ask_openai(
                spec, system, prompt, schema, client=client
            )
        span.set_attribute("langfuse.observation.output", text)
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if (
            not isinstance(data, dict)
            or set(data) != set(schema["required"])
            or not isinstance(data["reasoning"], str)
        ):
            raise JudgeDidNotAnswer(
                f"{spec.model} returned no structured verdict ({detail})"
            )
        answer, reasoning = data["answer"], data["reasoning"]
        if answer not in answers:
            raise JudgeDidNotAnswer(
                f"{spec.model} answered {answer!r}, not one of {sorted(answers)}"
            )
        return answer, reasoning


async def _ask_openai(
    spec: JudgeSpec, system: str, prompt: Prompt, schema: dict, *, client: Any = None
) -> tuple[str, str]:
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
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": prompt if isinstance(prompt, str) else "".join(prompt),
            },
        ],
        temperature=0,
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "verdict", "strict": True, "schema": schema},
        },
        **model_quirk_kwargs(spec.model),
    )
    usage = getattr(resp, "usage", None)
    _record_usage(
        getattr(usage, "prompt_tokens", None),
        getattr(usage, "completion_tokens", None),
    )
    choice = resp.choices[0]
    return (
        choice.message.content or "",
        f"finish_reason={getattr(choice, 'finish_reason', None)!r}",
    )


def _anthropic_content(prompt: Prompt) -> str | list[dict]:
    """A split prompt as two text blocks with the cache marker after the shared
    one, so later questions about the same reply read it from cache."""
    if isinstance(prompt, str):
        return prompt
    shared, own = prompt
    return [
        {"type": "text", "text": shared, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": own},
    ]


async def _ask_anthropic(
    spec: JudgeSpec, system: str, prompt: Prompt, schema: dict, *, client: Any = None
) -> tuple[str, str]:
    if client is None:
        from anthropic import AsyncAnthropic
        from core.config import settings

        client = AsyncAnthropic(api_key=settings.anthropic_api_key or "")
    resp = await client.messages.create(
        model=spec.model,
        max_tokens=4096,
        system=system,
        messages=[{"role": "user", "content": _anthropic_content(prompt)}],
        output_config={"format": {"type": "json_schema", "schema": schema}},
    )
    usage = getattr(resp, "usage", None)
    _record_usage(
        getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)
    )
    # A thinking block can come before the JSON text block, and the whole
    # max_tokens budget can go on thinking, leaving no text block at all.
    blocks = [b.text for b in resp.content if getattr(b, "text", None)]
    return (
        blocks[-1] if blocks else "",
        (
            f"stop_reason={getattr(resp, 'stop_reason', None)!r}, "
            f"blocks={[getattr(b, 'type', '?') for b in resp.content]}"
        ),
    )
