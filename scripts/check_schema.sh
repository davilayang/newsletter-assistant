#!/usr/bin/env bash
# Drift-check: live SQLite schemas vs per-DB DBML files under docs/schema/.
#
# Direction: live DB ⊆ DBML.
#   - Tables in the live DB that aren't in its DBML → drift (fails).
#   - Tables in DBML that aren't in the live DB → tolerated.
#
# Why one-way: some tables are lazy-created (e.g. corpus.db.extractions is
# only created on first MCP extract:// resource access, see
# extraction_cache.py:128). A fresh corpus.db legitimately won't have it,
# so symmetric `diff` would false-positive.
#
# Scope: table-level only. Column-level drift is out of scope for v1.
#
# Layout: one DBML file per DB under docs/schema/. The DB ↔ DBML pairing is
# explicit in PAIRS below — same-named tables across DBs render fine in
# their own files.

set -euo pipefail

SCHEMA_DIR="${SCHEMA_DIR:-docs/schema}"
DATA_DIR="${DATA_DIR:-data}"

# db_basename : dbml_filename
PAIRS=(
  "sessions:sessions.dbml"
  "corpus:corpus.dbml"
  "user_model:user_model.dbml"
)

extract_dbml_tables() {
  # Lines like `Table foo {` → `foo`.
  grep -E '^Table[[:space:]]+' "$1" | awk '{print $2}' | sort -u
}

extract_db_tables() {
  local db="$1"
  if [ ! -f "$db" ]; then
    return 0  # No live DB to check (fresh clone) — silently skip.
  fi
  # *_dormant = transitional rename-aside copies left by scripts/migrate_user_model.py,
  # dropped manually later — excluded from drift.
  sqlite3 "$db" ".schema" \
    | grep -oE 'CREATE TABLE[[:space:]]+(IF NOT EXISTS[[:space:]]+)?"?[a-zA-Z_][a-zA-Z0-9_]*"?' \
    | sed -E 's/CREATE TABLE[[:space:]]+(IF NOT EXISTS[[:space:]]+)?"?([a-zA-Z_][a-zA-Z0-9_]*)"?/\2/' \
    | grep -v sqlite_sequence \
    | grep -v '_dormant$' \
    | sort -u
}

fail=0

for pair in "${PAIRS[@]}"; do
  db_basename="${pair%%:*}"
  dbml_filename="${pair##*:}"
  db_path="$DATA_DIR/${db_basename}.db"
  dbml_path="$SCHEMA_DIR/$dbml_filename"

  if [ ! -f "$dbml_path" ]; then
    echo "ERROR: $dbml_path not found. Run from repo root."
    exit 2
  fi

  live_tables=$(extract_db_tables "$db_path")
  if [ -z "$live_tables" ]; then
    continue  # No DB file or no tables — fresh clone.
  fi

  dbml_tables=$(extract_dbml_tables "$dbml_path")
  missing=$(comm -23 <(echo "$live_tables") <(echo "$dbml_tables"))
  if [ -n "$missing" ]; then
    echo "DRIFT: $db_path has tables not declared in $dbml_path:"
    echo "$missing" | sed 's/^/  - /'
    fail=1
  fi
done

if [ "$fail" -eq 0 ]; then
  echo "Schema check OK."
else
  echo
  echo "Fix by adding the listed tables to the relevant docs/schema/*.dbml file,"
  echo "or by dropping them from the live DB if they're stale. See docs/schema/README.md"
  echo "for the edit protocol."
  exit 1
fi
