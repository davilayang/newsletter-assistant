from typing import Literal

from pydantic import BaseModel

Expect = Literal["grounded", "hedge", "refuse"]
Split = Literal["dev", "held_out", "adversarial", "layer1_gap"]


class VerifierItem(BaseModel):
    """One golden entry: run the real verifier + sub-agent against one (content, question)."""

    content_id: str
    question: str
    expect: Expect
    split: Split
    note: str = ""
