"""A text judge's reply as the structured-output call returns it, and the text
of the prompt it was sent."""

import json


def structured(answer: str | None) -> str:
    """The JSON a judge returns for `answer`; an empty answer stays empty, a
    judge that said nothing."""
    return json.dumps({"reasoning": "", "answer": answer}) if answer else ""


def prompt_text(content: str | list[dict]) -> str:
    """A user message's text, whether sent as one string or as content blocks."""
    if isinstance(content, str):
        return content
    return "".join(block["text"] for block in content)
