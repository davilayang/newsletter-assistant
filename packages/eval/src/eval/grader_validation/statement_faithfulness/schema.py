from pydantic import BaseModel, Field


class HarvestedStatement(BaseModel):
    content_id: str
    iid: int
    statement_text: str
    cited_indices: list[int] = Field(default_factory=list)
    source_arm: str
    stratum_tags: list[str] = Field(default_factory=list)
