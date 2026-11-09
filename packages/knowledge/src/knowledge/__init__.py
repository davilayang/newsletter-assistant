# knowledge package — newsletter scraping, parsing, and storage.
#
# New structure (2026-03-09):
#   knowledge.store         — unified SQLite store (data/corpus.db)
#   knowledge.fetcher       — tiered article fetcher (Jina → RapidAPI → headless browser)
#   knowledge.parsers       — per-source email parsers
#   knowledge.vector_store  — ChromaDB vector search (frontend, MCP resources)
#   knowledge.searcher_client — kp searcher client (voice recall, MCP search_knowledge)
#   knowledge.session_store — voice session audit (sessions/turns/tool_calls/llm_events/policy_log; lens_log frozen)
#   knowledge.user_store    — user-level facts + canonical profile_attrs (same DB file as session_store)
