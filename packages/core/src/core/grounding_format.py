"""Single-writer for the numbered citable-source string shared by the
ask_about_content prod path and the grounding eval runners."""


def format_numbered_source(units: list[str]) -> str:
    return "\n".join(f"[{i}] {u}" for i, u in enumerate(units))
