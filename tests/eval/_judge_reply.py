"""A text judge's reply as the structured-output call returns it."""

import json


def structured(answer: str | None) -> str:
    """The JSON a judge returns for `answer`; an empty answer stays empty, a
    judge that said nothing."""
    return json.dumps({"reasoning": "", "answer": answer}) if answer else ""
