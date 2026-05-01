"""Prompt handlers — return MCP message arrays the host renders.

Heavy work (resource reads, search) is delegated to the MCP host
calling our resources/tools, not done here.
"""

from pathlib import Path

from knowledge import session_store, store

from .uri import build_article_uri

_TEMPLATE_DIR = Path(__file__).parent / "prompts_templates"


def deep_dive(
    *,
    article_id: str,
    db_path: Path = store.DB_PATH,
) -> list[dict[str, str]]:
    row = store.get_content_by_id(article_id, db_path=db_path)
    if row is None:
        raise LookupError(f"article not found: {article_id}")

    article_uri = build_article_uri(row.source_key, article_id)
    claims_uri = f"extract://claims/{article_id}"
    conclusions_uri = f"extract://conclusions/{article_id}"
    quotes_uri = f"extract://quotes/{article_id}"

    system = (
        "You are helping the user produce a structured deep-dive note on an article "
        "they've previously fetched. The article and its extracted schemas are "
        "available as MCP resources — read them, then write the note."
    )
    user = (
        f"Resources to read:\n"
        f"- {article_uri}?content=full — full article body\n"
        f"- {claims_uri} — extracted key claims\n"
        f"- {conclusions_uri} — extracted conclusions\n"
        f"- {quotes_uri} — extracted notable quotes\n\n"
        f"Produce a markdown note with this exact structure:\n\n"
        f"```markdown\n"
        f"## Deep dive — {row.title}\n"
        f"**Source:** {row.url} | **Read on:** {row.stored_at}\n\n"
        f"### Key claims\n- ...\n\n"
        f"### Conclusions\n- ...\n\n"
        f"### Quotes worth keeping\n> ...\n\n"
        f"### My questions\n-\n"
        f"```\n\n"
        f"After producing the markdown, call core.notes.save_note() to persist it "
        f"to data/notes/<today>_notes.md."
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def voice_to_action(
    *,
    session_id: str | None,
    db_path: Path = session_store.DB_PATH,
) -> list[dict[str, str]]:
    if session_id is None:
        recent = session_store.get_recent_sessions(limit=1, db_path=db_path)
        if not recent:
            raise LookupError("no voice sessions available")
        session_id = recent[0].session_id

    sess = session_store.get_session(session_id, db_path=db_path)
    if sess is None:
        raise LookupError(f"session not found: {session_id}")

    template_text = (_TEMPLATE_DIR / "voice_to_action.txt").read_text()
    template_text = template_text.replace(
        "{{session_date}}", sess.started_at.date().isoformat()
    )

    transcript_uri = f"session://transcript/{session_id}"
    user = (
        f"Read the PII-scrubbed transcript at {transcript_uri}, then follow the "
        f"instructions in the system prompt to produce a TODO.md-ready block. "
        f"Resolve any article references in the transcript to article:// URIs "
        f"via the search_knowledge tool. After producing the markdown, do NOT "
        f"auto-write to TODO.md — present it to the user for review and append."
    )
    return [
        {"role": "system", "content": template_text},
        {"role": "user", "content": user},
    ]
