#!/usr/bin/env bash
# scripts/setup-langfuse.sh
# Create score configs in Langfuse from config/langfuse_scores.yaml.
#
# Reads LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL from .env.
# Idempotent — skips configs that already exist (matched by name).
#
# Usage:
#   ./scripts/setup-langfuse.sh              # uses .env
#   ./scripts/setup-langfuse.sh --dry-run    # preview without creating

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
SCORES_YAML="$PROJECT_DIR/config/langfuse_scores.yaml"
ENV_FILE="$PROJECT_DIR/.env"
DRY_RUN=false

[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=true

# Load .env
if [[ -f "$ENV_FILE" ]]; then
    # shellcheck disable=SC1090
    set -a; source <(grep -E '^(LANGFUSE_PUBLIC_KEY|LANGFUSE_SECRET_KEY|LANGFUSE_BASE_URL)=' "$ENV_FILE" | sed 's/^/export /'); set +a
fi

: "${LANGFUSE_PUBLIC_KEY:?Set LANGFUSE_PUBLIC_KEY in .env}"
: "${LANGFUSE_SECRET_KEY:?Set LANGFUSE_SECRET_KEY in .env}"
: "${LANGFUSE_BASE_URL:=https://cloud.langfuse.com}"

AUTH=$(echo -n "${LANGFUSE_PUBLIC_KEY}:${LANGFUSE_SECRET_KEY}" | base64)
API_URL="${LANGFUSE_BASE_URL%/}/api/public/score-configs"

# Fetch existing configs
echo "Fetching existing score configs..."
EXISTING=$(curl -sf -H "Authorization: Basic $AUTH" "$API_URL?limit=100" | python3 -c "
import json, sys
data = json.load(sys.stdin)
for c in data.get('data', []):
    print(c['name'])
" 2>/dev/null || true)

# Parse YAML and create configs
echo "Reading $SCORES_YAML"
echo ""

CREATED=0
SKIPPED=0
FAILED=0

# Parse YAML with Python (avoids yq dependency)
python3 -c "
import yaml, json, sys
with open('$SCORES_YAML') as f:
    configs = yaml.safe_load(f)
for c in configs:
    print(json.dumps(c))
" | while IFS= read -r config; do
    NAME=$(echo "$config" | python3 -c "import json,sys; print(json.load(sys.stdin)['name'])")

    # Skip if already exists
    if echo "$EXISTING" | grep -qx "$NAME"; then
        echo "  SKIP  $NAME (already exists)"
        SKIPPED=$((SKIPPED + 1))
        continue
    fi

    # Build API payload
    PAYLOAD=$(echo "$config" | python3 -c "
import json, sys
c = json.load(sys.stdin)
payload = {
    'name': c['name'],
    'dataType': c['data_type'],
    'description': c.get('description', ''),
}
if 'min_value' in c and c['min_value'] is not None:
    payload['minValue'] = c['min_value']
if 'max_value' in c and c['max_value'] is not None:
    payload['maxValue'] = c['max_value']
print(json.dumps(payload))
")

    if $DRY_RUN; then
        echo "  DRY   $NAME -> $PAYLOAD"
        continue
    fi

    # Create score config
    HTTP_CODE=$(curl -s -o /tmp/langfuse_response.json -w "%{http_code}" \
        -X POST "$API_URL" \
        -H "Authorization: Basic $AUTH" \
        -H "Content-Type: application/json" \
        -d "$PAYLOAD")

    if [[ "$HTTP_CODE" =~ ^2 ]]; then
        echo "  OK    $NAME"
        CREATED=$((CREATED + 1))
    else
        RESP=$(cat /tmp/langfuse_response.json 2>/dev/null || echo "no response")
        echo "  FAIL  $NAME (HTTP $HTTP_CODE): $RESP"
        FAILED=$((FAILED + 1))
    fi
done

echo ""
echo "Done."
