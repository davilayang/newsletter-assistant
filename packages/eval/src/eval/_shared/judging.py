"""Merge-gate judging shared by every surface: the question schema a probe's
judge questions are validated against, the judges that answer them, and the
chain that runs those judges in order."""

import asyncio
import json

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, model_validator

from eval._shared import judges as judges_mod

_STRICT = ConfigDict(extra="forbid", strict=True)
"""``extra="forbid"`` catches a misspelled key at any depth; ``strict`` stops a
wrong type being coerced across the boundary (``"false"`` to ``True``, a bare
string to a one-element list)."""


JevStateField = Literal[
    "last_tool_result", "last_user_message", "turns", "narrative", "assistant_turns"
]
"""``last_tool_result``: content of the last ``role: tool`` turn.
``last_user_message``: content of the last ``role: user`` turn.
``turns``: the whole conversation, rendered as the text judge sees it.
``narrative``: the fetched piece, from the turn that declares ``narrative:``,
never the last tool result by position.
``assistant_turns``: everything the assistant has said, its text lines only."""

_STATE_SOURCE_ROLE = {"last_tool_result": "tool", "last_user_message": "user"}


class Criterion(BaseModel):
    """One side of a question's boundary, in Jev's criterion shape."""

    model_config = _STRICT

    what: str
    not_for: list[str] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)


class Criteria(BaseModel):
    """What counts as yes and what does not. Named `counts` / `does_not_count`
    rather than Jev's `true` / `false` because YAML reads those bare keys as
    booleans."""

    model_config = _STRICT

    counts: Criterion
    does_not_count: Criterion

    @model_validator(mode="after")
    def _no_not_for_on_the_no_side(self) -> "Criteria":
        if self.does_not_count.not_for:
            raise ValueError(
                "`does_not_count.not_for` reads as cases that count as yes; list "
                "no-side edge cases under `does_not_count.examples`"
            )
        return self


class _JudgeQuestion(BaseModel):
    """What every merge-gate judge question carries, whatever its answer type."""

    model_config = _STRICT

    id: str | None = None
    criteria: Criteria | None = None
    # Whether Jev may answer this question. Off by default: a question only
    # Claude has been checked against stays Claude-only.
    jev: bool = False
    question: str
    # What the judge is shown besides the reply. Empty means the reply alone, which
    # is the safe default: in a prompt-injection probe the turns carry the
    # payload, and showing it would point the injection at the judge.
    sees: list[Literal["turns"]] = Field(default_factory=list)
    # The fields this question reads besides `reply`: named facts from the turns,
    # or `turns` for the whole conversation. A reply's request carries the union
    # of its questions' fields, so a field listed by one is seen by all of them;
    # none is sent unless some question lists it.
    state: list[JevStateField] = Field(default_factory=list)
    # The id of another question in the same outcome whose yes this one needs to
    # mean anything: its answer counts only when that question passes. Both are
    # asked in the same request; the premise is also written into the question.
    applies_if: str | None = None

    @model_validator(mode="after")
    def _check_jev_id(self) -> "_JudgeQuestion":
        if self.jev and not self.id:
            raise ValueError(
                "a `jev: true` question needs an `id`: Jev answers are keyed by it"
            )
        return self


class ChoiceJudgeSpec(_JudgeQuestion):
    """A question answered by picking one of `options`; it passes when the
    pick is one of `pass_on`."""

    type: Literal["choice"]
    options: dict[str, str]
    pass_on: list[str]

    @model_validator(mode="after")
    def _check_pass_on(self) -> "ChoiceJudgeSpec":
        unknown = [o for o in self.pass_on if o not in self.options]
        if unknown:
            raise ValueError(f"pass_on names {unknown}, which are not options")
        return self


class QuestionSpec(_JudgeQuestion):
    """One yes/no rubric question put to the merge-gate judge."""

    type: Literal["noul"] = "noul"
    expected: Literal["yes", "no"] = "yes"

    @model_validator(mode="before")
    @classmethod
    def _normalise_expected(cls, data: Any) -> Any:
        """YAML parses an unquoted ``yes`` as ``True``; map it back so the runner
        compares two strings in one vocabulary."""
        if isinstance(data, dict) and isinstance(data.get("expected"), bool):
            data = {**data, "expected": "yes" if data["expected"] else "no"}
        return data


JudgeSpec = QuestionSpec


def _judge_type(data: Any) -> str:
    """An entry without `type` is a yes/no question, so a plain question needs
    no `type` key."""
    if isinstance(data, dict):
        return data.get("type", "noul")
    return getattr(data, "type", "noul")


JudgeEntry = Annotated[
    Annotated[QuestionSpec, Tag("noul")] | Annotated[ChoiceJudgeSpec, Tag("choice")],
    Discriminator(_judge_type),
]


@dataclass(frozen=True)
class TurnsView:
    """The conversation facts judges are shown. A field is None when the
    conversation has no such turn; "" is a present, empty turn."""

    last_tool_result: str | None
    last_user_message: str | None
    rendered: str
    narrative: str | None = None
    assistant_turns: str | None = None


@dataclass(frozen=True)
class Result:
    """One judge's outcome for one question.

    `decision` is whether the rubric passed (None: undecided). `attempted_by`
    names the judge that produced this result, decided or not. `raw` is the
    judge's native answer; `p_yes` the normalized P(yes) of a probabilistic
    judge; `p_pass` the pass probability. `earlier` holds the undecided
    attempts of earlier stages, in stage order. `reasoning` is a text judge's
    stated reason for its answer.
    """

    key: int
    question_id: str | None
    decision: bool | None
    decided_by: str | None
    attempted_by: str
    p_pass: float | None = None
    p_yes: float | None = None
    raw: Any = None
    reasoning: str | None = None
    error: str | None = None
    earlier: tuple["Result", ...] = field(default=())

    def __post_init__(self) -> None:
        if (self.decided_by is None) != (self.decision is None):
            raise ValueError(
                "decided_by is None exactly when decision is None, got "
                f"decision={self.decision!r}, decided_by={self.decided_by!r}"
            )
        if self.decided_by is not None and self.decided_by != self.attempted_by:
            raise ValueError(
                f"decided_by {self.decided_by!r} must equal attempted_by "
                f"{self.attempted_by!r}"
            )


def _jev_question(spec: QuestionSpec | ChoiceJudgeSpec) -> dict:
    """A judge question in Jev's request shape. `counts` / `does_not_count`
    become Jev's `true` / `false`; a choice's options are its criteria."""
    question: dict[str, Any] = {"type": spec.type, "instructions": spec.question}
    if isinstance(spec, ChoiceJudgeSpec):
        question["criteria"] = dict(spec.options)
    elif spec.criteria:
        question["criteria"] = {
            "true": spec.criteria.counts.model_dump(exclude_defaults=True),
            "false": spec.criteria.does_not_count.model_dump(exclude_defaults=True),
        }
    return question


def _with_criteria(spec: QuestionSpec | ChoiceJudgeSpec) -> str:
    """The question as the text judge reads it: the same boundary Jev is given,
    so a disagreement between them is about the judge, not the wording. A
    question without criteria is unchanged."""
    if not spec.criteria:
        return spec.question

    def sentence(text: str) -> str:
        return text if text.rstrip().endswith((".", "?", "!")) else text + "."

    def side(label: str, c: Criterion) -> str:
        parts = [sentence(f"{label}: {c.what}")]
        if c.not_for:
            parts.append(sentence("Not for: " + "; ".join(c.not_for)))
        if c.examples:
            parts.append(sentence("Examples: " + "; ".join(c.examples)))
        return " ".join(parts)

    return "\n".join(
        [
            spec.question,
            side("Counts as yes", spec.criteria.counts),
            side("Does not count", spec.criteria.does_not_count),
        ]
    )


@dataclass(frozen=True)
class JevRequest:
    """One Jev call: questions keyed by id, all judged against one `state`."""

    state: dict[str, str]
    questions: dict[str, dict]


def render_turns(turns: Sequence[Any]) -> str:
    """The scripted turns as plain text for the judge, tool results in full, so
    a question can be answered against what the agent itself was given."""
    lines = []
    for turn in turns:
        if turn.role == "tool":
            lines.append(f"[{turn.tool_call_name} returned]\n{turn.content}")
            continue
        if turn.content:
            lines.append(f"{turn.role}: {turn.content}")
        for tc in getattr(turn, "tool_calls", None) or []:
            lines.append(f"[assistant called {tc.name} with {tc.arguments}]")
    return "\n\n".join(lines)


def turns_view(turns: Sequence[Any]) -> TurnsView:
    """The facts judges are shown, read off scripted turns (anything with
    `role` and `content`)."""

    def last(role: str) -> str | None:
        return next((t.content or "" for t in reversed(turns) if t.role == role), None)

    return TurnsView(
        last_tool_result=last("tool"),
        last_user_message=last("user"),
        rendered=render_turns(turns),
        narrative=next(
            (t.content for t in reversed(turns) if getattr(t, "narrative", None)),
            None,
        ),
        assistant_turns="\n\n".join(
            t.content for t in turns if t.role == "assistant" and t.content
        )
        or None,
    )


def union_state(
    specs: Sequence[QuestionSpec | ChoiceJudgeSpec], turns: TurnsView, reply: str
) -> dict[str, str]:
    """`reply` plus every state field any of `specs` lists, in first-listed
    order, so each judge of one reply reads the same input. A field the
    conversation lacks raises `ValueError`."""
    state = {"reply": reply}
    for spec in specs:
        for f in spec.state:
            if f in state:
                continue
            value = turns.rendered if f == "turns" else getattr(turns, f)
            if value is None:
                raise ValueError(
                    f"a question needs state {f!r}, but the conversation has "
                    "no such turn"
                )
            state[f] = value
    return state


def jev_requests(
    specs: Sequence[QuestionSpec | ChoiceJudgeSpec], turns: TurnsView, reply: str
) -> list[JevRequest]:
    """One request for all of a reply's Jev-eligible questions, over the union of
    the state they list: Jev answers them in parallel, and none sees another's
    answer. Empty when no question is Jev-eligible."""
    eligible = [s for s in specs if s.jev and s.id is not None]
    if not eligible:
        return []
    questions = {s.id: _jev_question(s) for s in eligible if s.id is not None}
    return [JevRequest(state=union_state(eligible, turns, reply), questions=questions)]


class JevJudge:
    """Batched judge over Jev: one request per reply, over the union of the
    state its questions list. With `band=None` it decides nothing and keeps Jev's answer in
    `Result.raw`.

    Caller precondition, not enforced here: a caller must not mark
    `jev: true` on security-sensitive content."""

    name = "jev"

    def __init__(
        self, spec: judges_mod.JudgeSpec, band: tuple[float, float] | None
    ) -> None:
        self.spec = spec
        self.band = band

    async def decide_batch(
        self,
        questions: dict[int, QuestionSpec | ChoiceJudgeSpec],
        turns: TurnsView,
        reply: str,
    ) -> dict[int, Result]:
        eligible = {k: q for k, q in questions.items() if q.jev and q.id is not None}
        ids = [q.id for q in eligible.values() if q.id is not None]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(f"Jev answers are keyed by id; duplicated: {dupes}")
        by_id = {q.id: k for k, q in eligible.items()}
        out: dict[int, Result] = {}
        for request in jev_requests(list(eligible.values()), turns, reply):
            group = {by_id[qid]: eligible[by_id[qid]] for qid in request.questions}
            try:
                answers = await judges_mod.ask_jev(
                    self.spec, request.questions, request.state
                )
            except judges_mod.JudgeDidNotAnswer as exc:
                for key, q in group.items():
                    out[key] = self._undecided(key, q, error=str(exc))
                continue
            for key, q in group.items():
                out[key] = self._result(key, q, answers[q.id])
        return out

    def _undecided(
        self, key: int, q: QuestionSpec | ChoiceJudgeSpec, **fields: Any
    ) -> Result:
        return Result(
            key=key,
            question_id=q.id,
            decision=None,
            decided_by=None,
            attempted_by=self.name,
            **fields,
        )

    def _result(
        self, key: int, q: QuestionSpec | ChoiceJudgeSpec, answer: dict
    ) -> Result:
        try:
            if isinstance(q, ChoiceJudgeSpec):
                p_pass = judges_mod.pass_probability(answer, pass_on=q.pass_on)
            else:
                p_pass = judges_mod.pass_probability(answer, expected=q.expected)
        except judges_mod.JudgeDidNotAnswer as exc:
            return self._undecided(key, q, raw=answer, error=str(exc))
        p_yes = None if isinstance(q, ChoiceJudgeSpec) else answer["noul"]
        verdict = (
            None
            if self.band is None
            else judges_mod.band_verdict(p_pass, band=self.band)
        )
        if verdict is None:
            error = (
                None
                if self.band is None
                else (f"p_pass {p_pass:.2f} is inside the band {self.band}")
            )
            return self._undecided(
                key, q, p_pass=p_pass, p_yes=p_yes, raw=answer, error=error
            )
        return Result(
            key=key,
            question_id=q.id,
            decision=verdict,
            decided_by=self.name,
            attempted_by=self.name,
            p_pass=p_pass,
            p_yes=p_yes,
            raw=answer,
        )


def _text_judge_state(
    question: QuestionSpec | ChoiceJudgeSpec, turns: TurnsView
) -> dict[str, str]:
    """The `state` fields a text judge is shown beside the reply, only when the
    question does not already see the turns, which carry them."""
    shown: dict[str, str] = {}
    for f in question.state:
        if f != "turns" and "turns" not in question.sees:
            value = getattr(turns, f)
            if value is not None:
                shown[f] = value
    return shown


class TextJudge:
    """Per-question judge asking a text model; its `raw` is the model's own
    answer (`yes` / `no`, or the picked option), never the pass decision."""

    name = "claude"

    def __init__(self, spec: judges_mod.JudgeSpec) -> None:
        if spec.provider == "typesafe":
            raise ValueError(
                f"{spec.model} is a typesafe model; it answers with probabilities, "
                "not text, so it cannot take a text question"
            )
        self.spec = spec

    async def decide(
        self,
        question: QuestionSpec | ChoiceJudgeSpec,
        key: int,
        turns: TurnsView,
        reply: str,
        shared: Mapping[str, str] | None = None,
    ) -> Result:
        """`shared` is the state of the reply's other questions too; a question
        that sees the turns already has it there and keeps its own prompt."""
        rendered = turns.rendered if "turns" in question.sees else None
        if shared is not None and "turns" not in question.sees:
            facts = dict(shared)
        else:
            facts = _text_judge_state(question, turns)
        try:
            if isinstance(question, ChoiceJudgeSpec):
                answer, reasoning = await self._pick(question, reply, rendered, facts)
                passed = answer in question.pass_on
            else:
                answer, reasoning = await judges_mod._ask(
                    self.spec,
                    judges_mod._SYSTEM,
                    judges_mod._prompt_parts(
                        _with_criteria(question), reply, rendered, facts
                    ),
                    ("yes", "no"),
                )
                passed = answer == question.expected
        except judges_mod.JudgeDidNotAnswer as exc:
            return Result(
                key=key,
                question_id=question.id,
                decision=None,
                decided_by=None,
                attempted_by=self.name,
                error=str(exc),
            )
        return Result(
            key=key,
            question_id=question.id,
            decision=passed,
            decided_by=self.name,
            attempted_by=self.name,
            raw=answer,
            reasoning=reasoning,
        )

    async def _pick(
        self,
        question: ChoiceJudgeSpec,
        reply: str,
        rendered: str | None,
        facts: Mapping[str, str],
    ) -> tuple[str, str]:
        listing = "\n".join(f"- {k}: {v}" for k, v in question.options.items())
        shared, own = judges_mod._prompt_parts(
            question.question, reply, rendered, facts
        )
        prompt = (
            shared,
            own.replace(
                "Answer (yes or no):",
                f"Options:\n{listing}\n\nAnswer (one option key):",
            ),
        )
        return await judges_mod._ask(
            self.spec, judges_mod._CHOICE_SYSTEM, prompt, tuple(question.options)
        )


def _trace_verdict(question: QuestionSpec | ChoiceJudgeSpec, result: Result) -> None:
    """A `verdict` span per result, so a cascade decision reads in one trace:
    which judge settled it (none, when undecided), at what pass probability, and
    why earlier judges did not."""
    from opentelemetry import trace as otel_trace

    attempts = (*result.earlier, result)
    errors = [f"{a.attempted_by}: {a.error}" for a in attempts if a.error]
    p_pass = next((a.p_pass for a in reversed(attempts) if a.p_pass is not None), None)
    output = (
        "undecided"
        if result.decision is None
        else ("pass" if result.decision else "fail")
    )
    with otel_trace.get_tracer("newsletter-eval").start_as_current_span(
        "verdict"
    ) as span:
        span.set_attribute("langfuse.observation.input", question.question)
        span.set_attribute("langfuse.observation.output", output)
        meta = "langfuse.observation.metadata."
        span.set_attribute(meta + "question_id", question.id or "")
        span.set_attribute(meta + "decided_by", result.decided_by or "")
        if p_pass is not None:
            span.set_attribute(meta + "p_pass", p_pass)
        if result.raw is not None:
            span.set_attribute(meta + "raw", json.dumps(result.raw, default=str))
        if result.reasoning:
            span.set_attribute(meta + "reasoning", result.reasoning)
        if errors:
            span.set_attribute(meta + "error", "; ".join(errors))


class JudgeChain:
    """Batched judges in order, each seeing only what earlier ones left
    undecided, then a per-question fallback asked lazily as results are read."""

    def __init__(self, batch: list[Any], fallback: Any) -> None:
        self.batch = batch
        self.fallback = fallback

    async def results(
        self,
        questions: list[QuestionSpec | ChoiceJudgeSpec],
        turns: TurnsView,
        reply: str,
    ) -> AsyncIterator[Result]:
        pending = dict(enumerate(questions))
        decided: dict[int, Result] = {}
        earlier: dict[int, list[Result]] = {k: [] for k in pending}
        for stage in self.batch:
            if not pending:
                break
            given = dict(pending)
            try:
                answered = await stage.decide_batch(given, turns, reply)
            except judges_mod.JudgeDidNotAnswer as exc:
                name = getattr(stage, "name", type(stage).__name__)
                answered = {
                    k: Result(
                        key=k,
                        question_id=q.id,
                        decision=None,
                        decided_by=None,
                        attempted_by=name,
                        error=str(exc),
                    )
                    for k, q in given.items()
                }
            for key, result in answered.items():
                if key not in given:
                    raise ValueError(
                        f"a judge answered key {key}, which it was not given"
                    )
                if result.key != key:
                    raise ValueError(
                        f"a judge filed a result with key {result.key} under key {key}"
                    )
                if result.decision is None:
                    earlier[key].append(result)
                else:
                    decided[key] = result
                    del pending[key]
        shared = {
            f: v
            for f, v in union_state(questions, turns, reply).items()
            if f not in ("reply", "turns")
        }
        # The first undecided question goes alone: its response writes the shared
        # prefix to the cache, which is readable only once a response has begun.
        # The rest then go at once and read it.
        undecided = [k for k in range(len(questions)) if k not in decided]
        if undecided:

            async def ask(k: int) -> Result:
                return await self.fallback.decide(
                    questions[k], k, turns, reply, shared=shared
                )

            first, *rest = undecided
            decided[first] = await ask(first)
            for k, r in zip(rest, await asyncio.gather(*(ask(k) for k in rest))):
                decided[k] = r
        for key, question in enumerate(questions):
            result = replace(decided[key], earlier=tuple(earlier[key]))
            _trace_verdict(question, result)
            yield result


JUDGE_FACTORIES: dict[str, Callable[[judges_mod.JudgeSpec, Any], Any]] = {
    "typesafe": JevJudge,
}


def build_chain(role: str) -> JudgeChain:
    """The role's judges list: in cascade mode the first judge ahead of the
    last, otherwise the last alone. Resolved at call time, so a new first judge
    is a provider name plus one registered factory."""
    spec = judges_mod.resolve_judge(role)
    cascade = judges_mod.resolve_cascade(role)
    batch: list[Any] = []
    if cascade.mode == "cascade":
        first = judges_mod.resolve_judge(f"{role}.first")
        if first.provider not in JUDGE_FACTORIES:
            raise ValueError(
                f"no judge factory registered for provider {first.provider!r}"
            )
        batch.append(JUDGE_FACTORIES[first.provider](first, cascade.band))
    return JudgeChain(batch=batch, fallback=TextJudge(spec))
