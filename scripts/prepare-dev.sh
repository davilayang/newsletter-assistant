#!/usr/bin/env bash
# Pre-flight checks for `make dev`. Runs sequentially; first failure exits non-zero.
#
# Each check is a function returning 0 (ok) or calling `fail` (which exits 1).
# Add a check by defining a function and appending its name to the CHECKS array.
#
# Env (sourced via Make's `-include .env.deploy`):
#   TAILNET_HOST              — required; routes the remote fetcher check
#   DEPLOY_TARGET / HETZNER_SERVER — at least one required for the SSH tunnel
#   IDENTITY_FILE             — optional SSH key
#   TTS_LOCAL_PORT  (3000)    — tunnel local port
#   TTS_REMOTE_PORT (8880)    — tunnel remote port

set -uo pipefail

TURN_DETECTOR_CACHE="${HOME}/.cache/huggingface/hub/models--livekit--turn-detector"
TTS_LOCAL_PORT="${TTS_LOCAL_PORT:-3000}"
TTS_REMOTE_PORT="${TTS_REMOTE_PORT:-8880}"

ok()   { echo "  ✓ $1"; }
fail() { echo "  ✗ $1" >&2; exit 1; }

# ── Checks ──────────────────────────────────────────────────────────────────

check_tailnet_host() {
  [[ -n "${TAILNET_HOST:-}" ]] \
    || fail "TAILNET_HOST not set in .env.deploy — required for fetcher routing"
  ok "TAILNET_HOST=${TAILNET_HOST}"
}

check_turn_detector() {
  # MultilingualModel() loads ONNX from the HF cache at runtime. Missing model
  # crashes the agent mid-startup; cheaper to detect + download here than to
  # let SSH tunnels dangle and the agent fail noisily 30s later.
  if ls "${TURN_DETECTOR_CACHE}"/snapshots/*/onnx/model_q8.onnx >/dev/null 2>&1; then
    ok "Turn-detector model cached"
    return 0
  fi
  echo "    Turn-detector model missing — downloading (also pulls Silero VAD)…"
  uv run python -m agent.agent download-files \
    || fail "Turn-detector / VAD download failed"
  ok "Turn-detector model downloaded"
}

check_ssh_tunnel_kokoro() {
  local target="${DEPLOY_TARGET:-${HETZNER_SERVER:-}}"
  [[ -n "$target" ]] || fail "DEPLOY_TARGET / HETZNER_SERVER not set"
  local id_flag=""
  [[ -n "${IDENTITY_FILE:-}" ]] && id_flag="-i ${IDENTITY_FILE}"

  # Drop any tunnel a previous run left behind on the same local port.
  lsof -ti tcp:"${TTS_LOCAL_PORT}" -sTCP:LISTEN 2>/dev/null | xargs -r kill 2>/dev/null || true

  # shellcheck disable=SC2086  # id_flag intentionally unquoted to expand to 0 or 2 args
  ssh -f -N -L "${TTS_LOCAL_PORT}:127.0.0.1:${TTS_REMOTE_PORT}" $id_flag "$target" \
    || fail "SSH tunnel to ${target} failed"

  local elapsed=0
  while ! curl -sf "http://localhost:${TTS_LOCAL_PORT}/v1/audio/voices" >/dev/null 2>&1; do
    elapsed=$((elapsed + 1))
    [[ $elapsed -ge 30 ]] && fail "Kokoro TTS not reachable after 30s"
    sleep 1
  done
  ok "Kokoro TTS reachable (tunnel ${TTS_LOCAL_PORT} → ${target}:${TTS_REMOTE_PORT})"
}

check_fetcher_health() {
  local url="https://${TAILNET_HOST}/fetcher/healthz"
  curl -sf "$url" >/dev/null \
    || fail "Fetcher not reachable at ${url} — is Tailnet up?"
  ok "Remote fetcher reachable"
}

# ── Dispatch ────────────────────────────────────────────────────────────────

CHECKS=(
  check_tailnet_host
  check_turn_detector
  check_ssh_tunnel_kokoro
  check_fetcher_health
)

for check in "${CHECKS[@]}"; do
  "$check"
done
