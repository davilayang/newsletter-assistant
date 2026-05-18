# src/knowledge/profile_vocab.py
# Controlled vocabulary for canonical Profile Card attributes (long-format
# rows in `profile_attrs`). Mirrors the relations.yaml discipline used by
# `facts.relation` — keep this set small and curated. Extend when the
# profile processor learns a new attribute (e.g. 'working_style',
# 'recurring_judgment') and the experiment validates it.

PROFILE_ATTRIBUTES: set[str] = {
    "role",
    "project",
    "expertise",
    "curiosity",
    "preference",
}
