from core.grounding import Statement
from pydantic import BaseModel, Field


class MustCover(BaseModel):
    # `claim`, not `statement`, and that is the rename applied rather than an
    # exception to it: a must_cover entry records a proposition the SOURCE
    # asserts, while `statement` now means one the agent produced. Renaming
    # would also fail to parse every row of the committed gold.jsonl.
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


class ItemOutput(BaseModel):
    iid: int
    rendered_answer: str = ""
    statements: list[Statement] = Field(default_factory=list)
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
