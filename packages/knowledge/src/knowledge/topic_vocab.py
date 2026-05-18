# src/knowledge/topic_vocab.py
# Controlled vocabulary for per-content Topic Card attributes (long-format
# rows in `topic_attrs`). Extension trigger differs from PROFILE_ATTRIBUTES:
# extraction-prompt evolution (v4 → v5 → v6). Add a key here when a new
# prompt revision consistently emits it AND the experiment validates it.
#
# `candidate_tie_backs` is JSON-encoded list in v1; split into per-row
# entries in a future version only if cross-content tie-back queries
# warrant it.

TOPIC_ATTRIBUTES: set[str] = {
    "title",
    "core_mechanism",
    "best_example",
    "second_example",
    "main_tension",
    "transferable_pattern",
    "candidate_tie_backs",
}
