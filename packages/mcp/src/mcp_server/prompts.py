"""Prompt handlers — return MCP message arrays the host renders.

Heavy work (resource reads, search) is delegated to the MCP host
calling our resources/tools, not done here. Prompt text lives in
``prompt_templates/`` — these handlers only orchestrate.
"""

from pathlib import Path

from knowledge import session_store, store

from ._internal.uri import encode_id_segment, piece_uri

_TEMPLATE_DIR = Path(__file__).parent / "prompt_templates"


def _render(template_name: str, **vars: str) -> str:
    """Load a template file and substitute ``{{var}}`` placeholders."""
    text = (_TEMPLATE_DIR / template_name).read_text()
    for key, value in vars.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def deep_dive(
    *,
    article_id: str,
    db_path: Path = store.DB_PATH,
) -> list[dict[str, str]]:
    """Produce a structured deep-dive markdown note for an article in the corpus."""
    row = store.get_content_by_id(article_id, db_path=db_path)
    if row is None:
        raise LookupError(f"article not found: {article_id}")

    system = _render("deep_dive_system.txt")
    view = f"kos://view/article/{encode_id_segment(article_id)}"
    user = _render(
        "deep_dive_user.txt",
        article_uri=piece_uri("article", article_id),
        claims_uri=f"{view}/extract/claims",
        conclusions_uri=f"{view}/extract/conclusions",
        quotes_uri=f"{view}/extract/quotes",
        title=row.title,
        url=row.url or "",
        stored_at=row.stored_at.isoformat() if row.stored_at else "unknown",
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def extract_session_todos(
    *,
    session_id: str | None,
    db_path: Path = session_store.DB_PATH,
) -> list[dict[str, str]]:
    """Extract action items from a voice-session transcript and format them as a TODO.md block.

    Defaults to the most recent session if ``session_id`` is omitted.
    """
    if session_id is None:
        recent = session_store.get_recent_sessions(limit=1, db_path=db_path)
        if not recent:
            raise LookupError("no voice sessions available")
        session_id = recent[0].session_id

    sess = session_store.get_session(session_id, db_path=db_path)
    if sess is None:
        raise LookupError(f"session not found: {session_id}")

    system = _render(
        "extract_session_todos_system.txt",
        session_date=sess.started_at.date().isoformat(),
    )
    user = _render(
        "extract_session_todos_user.txt",
        transcript_uri=piece_uri("session", session_id),
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
