#!/usr/bin/env bash
# Drift-check: live SQLite schemas vs docs/schema.dbml table declarations.
#
# Direction: live DB ⊆ DBML.
#   - Tables in the live DB that aren't in DBML → drift (fails).
#   - Tables in DBML that aren't in the live DB → tolerated.
#
# Why one-way: some tables are lazy-created (e.g. raw_store.db.extractions is
# only created on first MCP extract:// resource access, see
# extraction_cache.py:128). A fresh raw_store.db legitimately won't have it,
# so symmetric `diff` would false-positive.
#
# Scope: table-level only. Column-level drift is out of scope for v1.
#
# Aliases: the DBML can rename a table (used to disambiguate
# sessions.db.sessions vs research.db.sessions). Aliases are declared in
# docs/schema.dbml as comment lines of the form:
#   // ALIAS <db_basename>.<live_table_name> = <dbml_table_name>
# This script reads those lines and treats the live table as satisfied by
# the DBML name.

set -euo pipefail

DBML="${DBML:-docs/schema.dbml}"
DATA_DIR="${DATA_DIR:-data}"

if [ ! -f "$DBML" ]; then
  echo "ERROR: $DBML not found. Run from repo root."
  exit 2
fi

extract_dbml_tables() {
  # Lines like `Table foo {` → `foo`.
  grep -E '^Table[[:space:]]+' "$DBML" | awk '{print $2}' | sort -u
}

extract_db_tables() {
  local db="$1"
  if [ ! -f "$db" ]; then
    return 0  # No live DB to check (fresh clone) — silently skip.
  fi
  sqlite3 "$db" ".schema" \
    | grep -oE 'CREATE TABLE[[:space:]]+(IF NOT EXISTS[[:space:]]+)?"?[a-zA-Z_][a-zA-Z0-9_]*"?' \
    | sed -E 's/CREATE TABLE[[:space:]]+(IF NOT EXISTS[[:space:]]+)?"?([a-zA-Z_][a-zA-Z0-9_]*)"?/\2/' \
    | grep -v sqlite_sequence \
    | sort -u
}

# Apply aliases: for the given DB basename (e.g. "research"), rewrite live
# table names to their DBML equivalents using ALIAS lines in the DBML.
apply_aliases() {
  local db_basename="$1"
  local input
  input=$(cat)
  # ALIAS lines look like: // ALIAS research.sessions = research_sessions
  while IFS= read -r alias_line; do
    local live="${alias_line%% = *}"
    local dbml="${alias_line##* = }"
    local live_db="${live%%.*}"
    local live_table="${live##*.}"
    if [ "$live_db" = "$db_basename" ]; then
      input=$(echo "$input" | sed "s/^${live_table}$/${dbml}/")
    fi
  done < <(grep -E '^//[[:space:]]+ALIAS[[:space:]]+' "$DBML" \
             | sed -E 's|^//[[:space:]]+ALIAS[[:space:]]+||')
  echo "$input" | sort -u
}

dbml_tables=$(extract_dbml_tables)
fail=0

for db_path in "$DATA_DIR/sessions.db" "$DATA_DIR/raw_store.db" "$DATA_DIR/research.db"; do
  db_basename=$(basename "$db_path" .db)
  live_tables=$(extract_db_tables "$db_path" | apply_aliases "$db_basename")

  if [ -z "$live_tables" ]; then
    continue  # No DB file or no tables — fresh clone.
  fi

  # missing = live tables that aren't in DBML
  missing=$(comm -23 <(echo "$live_tables") <(echo "$dbml_tables"))
  if [ -n "$missing" ]; then
    echo "DRIFT: $db_path has tables not declared in $DBML:"
    echo "$missing" | sed 's/^/  - /'
    fail=1
  fi
done

if [ "$fail" -eq 0 ]; then
  echo "Schema check OK."
else
  echo
  echo "Fix by adding the listed tables to $DBML, or by dropping them from"
  echo "the live DB if they're stale. See docs/schema.md for the edit protocol."
  exit 1
fi
