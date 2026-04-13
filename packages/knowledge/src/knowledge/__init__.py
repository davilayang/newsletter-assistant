# knowledge package — newsletter scraping, parsing, and storage.
#
# New structure (2026-03-09):
#   knowledge.store         — unified SQLite store (data/raw_store.db)
#   knowledge.fetcher       — tiered article fetcher (Jina → RapidAPI → headless browser)
#   knowledge.parsers       — per-source email parsers
#   knowledge.vector_store  — ChromaDB vector search
#   knowledge.session_store — voice session transcripts + preferences
#   knowledge.research_store — research panel sessions, messages, contexts, documents
