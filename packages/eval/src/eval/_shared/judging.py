"""The merge-gate judge question schema: what a probe's judge questions are
validated against, shared by every surface that poses or answers them."""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, model_validator

_STRICT = ConfigDict(extra="forbid", strict=True)
"""``extra="forbid"`` catches a misspelled key at any depth; ``strict`` stops a
wrong type being coerced across the boundary (``"false"`` to ``True``, a bare
string to a one-element list)."""


JevStateField = Literal["last_tool_result", "last_user_message"]
"""``last_tool_result``: content of the last ``role: tool`` turn.
``last_user_message``: content of the last ``role: user`` turn."""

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
    # What Jev is shown besides `reply`: one named fact from the turns, never the
    # turns themselves, because Jev's accuracy drops as its input grows.
    state: list[JevStateField] = Field(default_factory=list)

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
    """An entry without `type` is a yes/no question, as every entry was before
    `type` existed."""
    if isinstance(data, dict):
        return data.get("type", "noul")
    return getattr(data, "type", "noul")


JudgeEntry = Annotated[
    Annotated[QuestionSpec, Tag("noul")] | Annotated[ChoiceJudgeSpec, Tag("choice")],
    Discriminator(_judge_type),
]
