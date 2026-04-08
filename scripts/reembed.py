#!/usr/bin/env python3
"""Re-embed all content from raw_store, sessions, and notes into ChromaDB.

Run after changing the embedding model to rebuild the vector index.

Usage:
    uv run python scripts/reembed.py
"""

import shutil
import sys
import time

from pathlib import Path

# Ensure project packages are importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "knowledge" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core" / "src"))

from core.notes import NOTES_DIR
from knowledge import store, vector_store
from knowledge.session_store import get_recent_sessions, get_session_turns


def main() -> None:
    chroma_path = vector_store.CHROMA_PATH

    # Wipe existing ChromaDB data (old embeddings are incompatible)
    if chroma_path.exists():
        print(f"Removing old ChromaDB data at {chroma_path} ...")
        shutil.rmtree(chroma_path)

    # Re-embed articles from raw_store
    contents = [c for c in store.get_contents() if c.content_md]
    print(
        f"Re-embedding {len(contents)} articles "
        f"with model: {vector_store.EMBEDDING_MODEL}"
    )
    t0 = time.time()
    for i, item in enumerate(contents, 1):
        title = item.title or item.content_id
        print(f"  [{i}/{len(contents)}] {title}")
        meta: dict = {
            "title": item.title,
            "author": item.author,
            "content_date": item.content_date.isoformat() if item.content_date else "",
        }
        if item.url:
            meta["url"] = item.url
        vector_store.upsert_content(
            content_id=item.content_id,
            content_md=item.content_md,
            metadata=meta,
        )
    article_elapsed = time.time() - t0
    print(f"  Articles done: {len(contents)} in {article_elapsed:.1f}s")

    # Re-embed session transcripts
    sessions = get_recent_sessions(limit=100)
    sessions_with_turns = []
    for s in sessions:
        turns = get_session_turns(s.session_id)
        if turns:
            sessions_with_turns.append((s, turns))

    print(f"Re-embedding {len(sessions_with_turns)} sessions ...")
    t0 = time.time()
    for i, (s, turns) in enumerate(sessions_with_turns, 1):
        date_str = s.started_at.strftime("%Y-%m-%d %H:%M") if s.started_at else s.session_id
        print(f"  [{i}/{len(sessions_with_turns)}] {date_str} ({len(turns)} turns)")
        turns_text = "\n".join(f"{t.role}: {t.content}" for t in turns)
        meta = {
            "session_id": s.session_id,
            "started_at": s.started_at.isoformat() if s.started_at else "",
        }
        vector_store.upsert_session(s.session_id, turns_text, meta)
    session_elapsed = time.time() - t0
    print(f"  Sessions done: {len(sessions_with_turns)} in {session_elapsed:.1f}s")

    # Re-embed notes files
    notes_files = sorted(NOTES_DIR.glob("*_notes.md")) if NOTES_DIR.exists() else []
    notes_indexed = 0
    if notes_files:
        print(f"Re-embedding {len(notes_files)} notes files ...")
        t0 = time.time()
        for i, nf in enumerate(notes_files, 1):
            notes_date = nf.stem.removesuffix("_notes")
            content = nf.read_text()
            if not content.strip():
                continue
            print(f"  [{i}/{len(notes_files)}] {notes_date}")
            vector_store.upsert_notes(notes_date=notes_date, notes_md=content)
            notes_indexed += 1
        notes_elapsed = time.time() - t0
        print(f"  Notes done: {notes_indexed} in {notes_elapsed:.1f}s")
    else:
        notes_elapsed = 0.0
        print("No notes files found, skipping.")

    print(
        f"\nDone. Total: {len(contents)} articles + "
        f"{len(sessions_with_turns)} sessions + "
        f"{notes_indexed} notes in "
        f"{article_elapsed + session_elapsed + notes_elapsed:.1f}s"
    )


if __name__ == "__main__":
    main()
