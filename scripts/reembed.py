#!/usr/bin/env python3
"""Re-embed all content from raw_store and sessions into ChromaDB.

Run after changing the embedding model to rebuild the vector index.

Usage:
    uv run python scripts/reembed.py
"""

import shutil
import sys

from pathlib import Path

# Ensure project packages are importable
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "knowledge" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packages" / "core" / "src"))

from knowledge import store, vector_store
from knowledge.session_store import get_recent_sessions, get_session_turns


def main() -> None:
    chroma_path = vector_store.CHROMA_PATH

    # Wipe existing ChromaDB data (old embeddings are incompatible)
    if chroma_path.exists():
        print(f"Removing old ChromaDB data at {chroma_path} ...")
        shutil.rmtree(chroma_path)

    # Re-embed articles from raw_store
    print(f"Re-embedding articles with model: {vector_store.EMBEDDING_MODEL}")
    contents = [c for c in store.get_contents() if c.content_md]
    count = vector_store.rebuild_from_contents(contents)
    print(f"  Articles re-embedded: {count}")

    # Re-embed session transcripts
    sessions = get_recent_sessions(limit=100)
    session_count = 0
    for s in sessions:
        turns = get_session_turns(s.session_id)
        if not turns:
            continue
        turns_text = "\n".join(f"{t.role}: {t.content}" for t in turns)
        meta = {
            "session_id": s.session_id,
            "started_at": s.started_at.isoformat() if s.started_at else "",
        }
        vector_store.upsert_session(s.session_id, turns_text, meta)
        session_count += 1
    print(f"  Sessions re-embedded: {session_count}")

    print("Done.")


if __name__ == "__main__":
    main()
