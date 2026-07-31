from pydantic import BaseModel, Field


class HarvestedClaim(BaseModel):
    content_id: str
    iid: int
    claim_text: str
    cited_indices: list[int] = Field(default_factory=list)
    source_arm: str
    stratum_tags: list[str] = Field(default_factory=list)
