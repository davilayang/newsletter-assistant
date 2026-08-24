from core.grounding import Statement
from pydantic import BaseModel, Field


class MustCover(BaseModel):
    # Stays `claim` while the answer-time object is `Statement`: this is a
    # human-authored fact the SOURCE makes, matching knowledge-pipeline's
    # source-scoped `claim` — and it is a key in the committed gold.jsonl, so
    # renaming it would silently fail to parse every gold row.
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
