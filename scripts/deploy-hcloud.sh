#!/usr/bin/env bash
# Deploy newsletter-assistant to a Hetzner VPS via Docker Compose.
#
# Prerequisites:
#   Run ./scripts/bootstrap-hcloud.sh first to provision the server.
#
# Usage:
#   ./scripts/deploy-hcloud.sh setup                # Setup only
#   ./scripts/deploy-hcloud.sh deploy               # Pull latest, Rebuild & Restart
#   ./scripts/deploy-hcloud.sh deploy --no-build    # Restart Only
#
# Config is loaded from .env.deploy (create from .env.deploy.example).
# Env vars can also be set inline: HETZNER_SERVER=... ./scripts/deploy-hcloud.sh deploy
#
# Variables:
#   HETZNER_SERVER or DEPLOY_TARGET    SSH target for the deploy user (required)
#   DEPLOY_USER       Non-root user created during bootstrap (default: deploy)
#   DEPLOY_TARGET     SSH target for setup/deploy commands (default: DEPLOY_USER@SERVER_IP)
#   REPO_URL          Git clone URL (default: git@github.com:davilayang/newsletter-assistant.git)
#   TAILSCALE_SERVE   Set to 1 to enable Tailscale Serve on port 8080

set -euo pipefail

# --- Config ------------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

# Source deploy config if it exists
if [ -f "${PROJECT_DIR}/.env.deploy" ]; then
    set -a
    # shellcheck source=/dev/null
    source "${PROJECT_DIR}/.env.deploy"
    set +a
fi

HETZNER_SERVER="${HETZNER_SERVER:-}"
DEPLOY_USER="${DEPLOY_USER:-deploy}"
REPO_URL="${REPO_URL:-git@github.com:davilayang/newsletter-assistant.git}"
REMOTE_DIR="newsletter-assistant"
TAILSCALE_SERVE="${TAILSCALE_SERVE:-}"

# --- Helpers -----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
warn()  { printf "\033[1;33mWARN: %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

usage() {
    sed -n '2,/^$/s/^# //p' "$0"
    exit 1
}

# Derive SERVER_IP from HETZNER_SERVER (strip user@ prefix)
server_ip() { echo "${HETZNER_SERVER#*@}"; }

# SSH target for setup/deploy commands (deploy user)
deploy_target() { echo "${DEPLOY_TARGET:-${DEPLOY_USER}@$(server_ip)}"; }

# --- Pre-flight checks -------------------------------------------------------

cd "$PROJECT_DIR"

# --- Remote helpers -----------------------------------------------------------

# Run a command on the server as deploy user
run_deploy() {
    ssh -o ConnectTimeout=10 "$(deploy_target)" "$@"
}

# Compose command with production env overrides
compose_cmd() {
    echo "APP_HOST=0.0.0.0 AGENT_MODE=start docker compose"
}

# ==============================================================================
# SETUP — one-time project setup (as deploy user)
# ==============================================================================

do_setup() {
    if [ -z "${DEPLOY_TARGET:-}" ] && [ -z "${HETZNER_SERVER:-}" ]; then
        error "Set DEPLOY_TARGET or HETZNER_SERVER"
    fi

    # Verify local files exist
    for f in docker-compose.yml .env; do
        [ -f "$f" ] || error "Missing $f — run from project root"
    done
    [ -d creds ] || error "Missing creds/ directory"
    [ -d config ] || error "Missing config/ directory"

    local target
    target="$(deploy_target)"

    info "Setting up project on ${target}..."
    ssh -o ConnectTimeout=10 "$target" true 2>/dev/null \
        || error "Cannot SSH to ${target} — run 'bootstrap' first"

    # Clone repo
    if run_deploy "[ -d ~/${REMOTE_DIR}/.git ]" 2>/dev/null; then
        info "Repo already cloned, pulling latest..."
        run_deploy "cd ~/${REMOTE_DIR} && git pull origin main"
    else
        info "Cloning repo..."
        run_deploy "git clone ${REPO_URL} ~/${REMOTE_DIR}"
    fi

    # Copy secrets (one-time — deploy does NOT re-sync these)
    info "Copying .env, creds/, and config/..."
    rsync -azv .env "${target}:~/${REMOTE_DIR}/"
    rsync -azv creds/ "${target}:~/${REMOTE_DIR}/creds/"
    rsync -azv config/ "${target}:~/${REMOTE_DIR}/config/"

    # Create data directory
    run_deploy "mkdir -p ~/${REMOTE_DIR}/data"

    # Tailscale Serve (if requested)
    if [ "${TAILSCALE_SERVE}" = "1" ]; then
        info "Enabling Tailscale Serve on port 8080..."
        run_deploy "sudo tailscale serve --bg --https=443 8080" \
            || warn "Tailscale Serve failed — enable manually: sudo tailscale serve --bg --https=443 8080"
    fi

    # ── Summary ──────────────────────────────────────────────────────────────

    echo ""
    echo "========================================="
    echo " Setup complete!"
    echo "========================================="
    echo ""
    echo " SSH:     ssh ${target}"
    echo " Project: ~/${REMOTE_DIR}"
    echo ""
    echo " Next step:"
    echo "   ./scripts/deploy-hetzner.sh deploy"
    echo ""
}

# ==============================================================================
# DEPLOY — pull latest, rebuild, restart
# ==============================================================================

do_deploy() {
    if [ -z "${DEPLOY_TARGET:-}" ] && [ -z "${HETZNER_SERVER:-}" ]; then
        error "Set DEPLOY_TARGET or HETZNER_SERVER"
    fi

    local target
    target="$(deploy_target)"

    info "Deploying to ${target}..."
    ssh -o ConnectTimeout=10 "$target" true 2>/dev/null \
        || error "Cannot SSH to ${target}"

    # Verify .env exists on server
    run_deploy "[ -f ~/${REMOTE_DIR}/.env ]" \
        || error ".env not found on server — run 'setup' first"

    # Pull latest code
    info "Pulling latest from main..."
    run_deploy "cd ~/${REMOTE_DIR} && git fetch origin && git reset --hard origin/main"

    # Sync config/ only (tracked in git but may have local overrides)
    rsync -azv config/ "${target}:~/${REMOTE_DIR}/config/"

    local compose
    compose="$(compose_cmd)"

    # Build and restart
    if [ "${1:-}" != "--no-build" ]; then
        info "Building images on server..."
        run_deploy "cd ~/${REMOTE_DIR} && ${compose} build"
    else
        info "Skipping image build (--no-build)"
    fi

    info "Restarting services..."
    run_deploy "cd ~/${REMOTE_DIR} && ${compose} up -d --force-recreate"

    # Prune old images to save disk space
    run_deploy "docker image prune -f" || true

    info "Verifying..."
    run_deploy "cd ~/${REMOTE_DIR} && ${compose} ps"

    echo ""
    info "Deploy complete!"
    info "Access via Tailscale — check: ssh ${target} 'tailscale serve status'"
}

# ==============================================================================
# Main
# ==============================================================================

case "${1:-}" in
    setup)  do_setup ;;
    deploy) do_deploy "${2:-}" ;;
    *)      usage ;;
esac
