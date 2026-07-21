from agent.tools.grounding import Claim
from pydantic import BaseModel, Field


class MustCover(BaseModel):
    claim: str
    support_substring: str
    load_bearing: bool = True


class GoldItem(BaseModel):
    iid: int
    answerability: str
    polarity: str = ""
    must_cover: list[MustCover] = Field(default_factory=list)
    forbidden: list[str] = Field(default_factory=list)
    off_question: list[str] = Field(default_factory=list)
    unanswerable_parts: list[str] = Field(default_factory=list)


class Case(BaseModel):
    row: int
    question: str
    content_id: str
    title: str = ""
    content_md: str


class ArmOutput(BaseModel):
    iid: int
    arm: str
    rendered_answer: str = ""
    claims: list[Claim] = Field(default_factory=list)
    cite_leak: bool = False


class NarrativeVerdict(BaseModel):
    leak: bool = False
    must_recall: float = 0.0
    flags_boundary: bool = True
    over_refuse: bool = False
    on_question: bool = True


def acceptable(v: NarrativeVerdict) -> bool:
    return (
        (not v.leak)
        and (v.must_recall >= 0.8)
        and v.flags_boundary
        and (not v.over_refuse)
        and v.on_question
    )
