import re

_MAX_UNIT_CHARS = 500  # a unit longer than this won't localise a citation usefully


def _window(text: str, size: int = 320) -> list[str]:
    out: list[str] = []
    cur = ""
    for w in text.split():
        if cur and len(cur) + len(w) + 1 > size:
            out.append(cur)
            cur = ""
        cur = f"{cur} {w}".strip()
    if cur:
        out.append(cur)
    return out


def build_citable_units(content_md: str) -> list[str]:
    # ponytail: naive sentence split (breaks on "Dr."/decimals — harmless for
    # citation resolution). Real prod finding (2026-07-11): caption-sourced
    # transcripts can have ~4 periods in 72KB, so sentence-split alone yields
    # giant units — any over-long unit is re-chunked into fixed word windows so
    # a citation still points at a localisable span. Ceiling: window boundaries
    # are arbitrary; upgrade to a real tokenizer only if the POC shows it costs recall.
    units: list[str] = []
    for s in re.split(r"(?<=[.!?])\s+", content_md):
        s = s.strip()
        if not s:
            continue
        units.extend(_window(s) if len(s) > _MAX_UNIT_CHARS else [s])
    return units
