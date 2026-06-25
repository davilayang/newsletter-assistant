#!/usr/bin/env bash
# Deploy newsletter-assistant to a Hetzner VPS via Docker Compose.
#
# Prerequisites:
#   Run ./scripts/bootstrap-hcloud.sh first to provision the server.
#
# Usage:
#   ./scripts/deploy-hcloud.sh setup                                # Setup only
#   ./scripts/deploy-hcloud.sh deploy                               # Pull main, Rebuild & Restart
#   ./scripts/deploy-hcloud.sh deploy --no-build                    # Restart Only
#   ./scripts/deploy-hcloud.sh deploy --branch fix/foo              # Deploy a feature branch (for testing)
#   ./scripts/deploy-hcloud.sh deploy --branch fix/foo --no-build   # Branch deploy, restart only
#   ./scripts/deploy-hcloud.sh push-creds                           # Push local credentials to server
#   ./scripts/deploy-hcloud.sh serve                                # Point Tailscale Serve at Caddy router
#   ./scripts/deploy-hcloud.sh pull-data                            # Archive local data/ + snapshot prod SQLite DBs (.backup) → local
#
# Config is loaded from .env.deploy (create from .env.deploy.example).
# Env vars can also be set inline: HETZNER_SERVER=... ./scripts/deploy-hcloud.sh deploy
#
# Variables:
#   IDENTITY_FILE     Path to SSH private key (required)
#   HETZNER_SERVER or DEPLOY_TARGET    SSH target for the deploy user (required)
#   REPO_URL          Git clone URL (required)
#   DEPLOY_USER       Non-root user created during bootstrap (default: deploy)
#   DEPLOY_TARGET     SSH target for setup/deploy commands (default: DEPLOY_USER@SERVER_IP)
#   TAILSCALE_SERVE   Set to 1 to print a post-setup reminder to run `serve`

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

# Set Variables from .env.deploy
: "${IDENTITY_FILE:=}"
: "${DEPLOY_USER:=deploy}"
: "${DEPLOY_PASSWORD:=}"
: "${TAILSCALE_SERVE:=}"
REMOTE_DIR="newsletter-assistant"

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

[ -n "${HETZNER_SERVER:-}" ] || [ -n "${DEPLOY_TARGET:-}" ] \
    || error "Set HETZNER_SERVER or DEPLOY_TARGET in .env.deploy"
[ -n "${REPO_URL:-}" ] \
    || error "Set REPO_URL in .env.deploy"
[ -n "${IDENTITY_FILE}" ] || error "Set IDENTITY_FILE in .env.deploy (e.g. ~/.ssh/id_ed25519)"
[ -f "${IDENTITY_FILE}" ] || error "Identity file not found: ${IDENTITY_FILE}"

cd "$PROJECT_DIR"

# --- Remote helpers -----------------------------------------------------------

# SSH options with identity file
ssh_opts() { echo "-o ConnectTimeout=10 -i ${IDENTITY_FILE} -o IdentitiesOnly=yes"; }

# Run a command on the server as deploy user
run_deploy() {
    ssh $(ssh_opts) "$(deploy_target)" "$@"
}

# Run a `sudo` command on the server, piping DEPLOY_PASSWORD on stdin so
# `sudo -S` can read it. Use this for any remote command that needs root
# (e.g. `tailscale serve`) — without this, sudo errors out with "a terminal
# is required to read the password" because ssh is invoked without -t.
# Same pattern as bootstrap-hcloud.sh, which already requires DEPLOY_PASSWORD.
run_deploy_sudo() {
    [ -n "${DEPLOY_PASSWORD}" ] \
        || error "DEPLOY_PASSWORD not set in .env.deploy (needed for remote sudo)"
    ssh $(ssh_opts) "$(deploy_target)" "sudo -S -p '' $*" <<<"${DEPLOY_PASSWORD}"
}

# Compose command with production env overrides.
# APP_HOST is intentionally left at the default (127.0.0.1) — Tailscale Serve
# hits Caddy via loopback, and the host firewall blocks public ports anyway,
# so 127.0.0.1 binding is defense-in-depth.
compose_cmd() {
    echo "AGENT_MODE=start docker compose --profile tools --profile tts"
}

# ==============================================================================
# SETUP — one-time project setup (as deploy user)
# ==============================================================================

do_setup() {
    # Verify local files exist
    for f in docker-compose.yml .env; do
        [ -f "$f" ] || error "Missing $f — run from project root"
    done
    [ -d creds ] || error "Missing creds/ directory"
    [ -d config ] || error "Missing config/ directory"

    local target
    target="$(deploy_target)"

    info "Setting up project on ${target}..."
    run_deploy true 2>/dev/null \
        || error "Cannot SSH to ${target} — run 'bootstrap' first"

    # Clone repo
    if run_deploy "[ -d ~/${REMOTE_DIR}/.git ]" 2>/dev/null; then
        info "Repo already cloned, pulling latest..."
        run_deploy "cd ~/${REMOTE_DIR} && git pull origin main"
    else
        info "Cloning repo..."
        run_deploy "git clone ${REPO_URL} ~/${REMOTE_DIR}"
    fi

    # Copy config and credentials
    info "Copying .env.example, creds/, and config/..."
    rsync -azv -e "ssh $(ssh_opts)" .env.example "${target}:~/${REMOTE_DIR}/"
    rsync -azv -e "ssh $(ssh_opts)" creds/ "${target}:~/${REMOTE_DIR}/creds/"
    rsync -azv -e "ssh $(ssh_opts)" config/ "${target}:~/${REMOTE_DIR}/config/"

    # Create data directory
    run_deploy "mkdir -p ~/${REMOTE_DIR}/data"

    # Tailscale Serve (if requested) — requires root, print manual command
    if [ "${TAILSCALE_SERVE}" = "1" ]; then
        warn "Point Tailscale Serve at Caddy after services are up:"
        warn "  ./scripts/deploy-hcloud.sh serve"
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
    echo " Next steps:"
    echo "   1. ssh ${target} 'cd ~/${REMOTE_DIR} && cp .env.example .env && nano .env'"
    echo "   2. ./scripts/deploy-hcloud.sh deploy"
    echo ""
}

# ==============================================================================
# DEPLOY — pull latest, rebuild, restart
# ==============================================================================

do_deploy() {
    local target branch="main" no_build=0
    target="$(deploy_target)"

    # Parse flags. Order-independent; supports --branch X, --branch=X, --no-build.
    while [ $# -gt 0 ]; do
        case "$1" in
            --no-build)  no_build=1; shift ;;
            --branch)    [ -n "${2:-}" ] || error "--branch requires a name"
                         branch="$2"; shift 2 ;;
            --branch=*)  branch="${1#*=}"; shift ;;
            "") shift ;;  # tolerate empty positional from old single-arg call sites
            *) error "Unknown deploy flag: $1 (see usage at top of script)" ;;
        esac
    done

    info "Deploying to ${target}..."
    [ "${branch}" != "main" ] && warn "Deploying branch '${branch}', not main — testing build, do not leave running"

    # Verify the branch exists on origin before touching the server, so a typo
    # fails fast with a clear message instead of after SSH + fetch with a
    # cryptic `ambiguous argument 'origin/<branch>'` from git reset.
    [ -n "${REPO_URL}" ] || error "REPO_URL not set in .env.deploy"
    if ! git ls-remote --exit-code --heads "${REPO_URL}" "${branch}" >/dev/null 2>&1; then
        error "Branch '${branch}' does not exist on ${REPO_URL}. Did you push it?"
    fi

    run_deploy true 2>/dev/null \
        || error "Cannot SSH to ${target}"

    # Verify .env exists on server
    run_deploy "[ -f ~/${REMOTE_DIR}/.env ]" \
        || error ".env not found on server — run 'setup' first"

    # Pull requested branch
    info "Pulling latest from ${branch}..."
    run_deploy "cd ~/${REMOTE_DIR} && git fetch origin && git reset --hard origin/${branch}"

    # Sync config/ only (tracked in git but may have local overrides)
    rsync -azv -e "ssh $(ssh_opts)" config/ "${target}:~/${REMOTE_DIR}/config/"

    # Populate data/codebases/ for the research panel context picker
    info "Populating codebases..."
    run_deploy "mkdir -p ~/${REMOTE_DIR}/data/codebases"
    local cb="~/${REMOTE_DIR}/data/codebases"
    for repo in \
        git@github.com:davilayang/newsletter-assistant.git  \
        https://github.com/davilayang/knowledge-pipeline.git \
    ; do
        local name
        name="$(basename "$repo" .git)"
        run_deploy "[ -d ${cb}/${name}/.git ] && git -C ${cb}/${name} fetch origin && git -C ${cb}/${name} reset --hard origin/main || git clone --depth 1 -b main ${repo} ${cb}/${name}"
        info "  ${name} ✓"
    done

    local compose
    compose="$(compose_cmd)"

    # Build and restart
    if [ "${no_build}" -ne 1 ]; then
        info "Building images on server..."
        run_deploy "cd ~/${REMOTE_DIR} && ${compose} build"
    else
        info "Skipping image build (--no-build)"
    fi

    # agent + mcp run as appuser (uid 1000). Align the shared data dir and the
    # model-cache volume to uid 1000 BEFORE download-files (which now runs as
    # appuser) and before the containers start — otherwise writes to root-owned
    # paths fail. Done via a root container (the docker daemon is root) rather
    # than `sudo chown`, because the deploy user has no passwordless sudo.
    # Idempotent.
    info "Aligning data + model-cache ownership to uid 1000..."
    run_deploy "cd ~/${REMOTE_DIR} && docker run --rm -u 0 -v \"\$(pwd)/data:/d\" alpine chown -R 1000:1000 /d"
    run_deploy "docker run --rm -u 0 -v ${REMOTE_DIR}_model-cache:/v alpine chown -R 1000:1000 /v"

    # Populate the model-cache volume with HF models the agent needs at startup
    # (LiveKit turn-detector languages.json/ONNX/tokenizer). Idempotent — HF
    # download_from_hub no-ops when already cached. Required because the named
    # volume shadows any HF cache baked into the image.
    info "Ensuring model cache is populated..."
    run_deploy "cd ~/${REMOTE_DIR} && ${compose} run --rm --no-deps agent agent.agent download-files"

    info "Restarting services..."
    run_deploy "cd ~/${REMOTE_DIR} && ${compose} up -d --force-recreate"

    # Prune old images to save disk space
    run_deploy "docker image prune -f" || true

    info "Verifying..."
    run_deploy "cd ~/${REMOTE_DIR} && ${compose} ps"

    echo ""
    info "Deploy complete!"
    info "Access via Tailscale — check: ssh ${target} 'tailscale serve status'"
    info "Point Tailscale Serve at Caddy (run once per host, or after Caddy port changes):"
    info "  ./scripts/deploy-hcloud.sh serve"
}

# ==============================================================================
# SERVE — reconcile Tailscale Serve to point at the Caddy router
# ==============================================================================
#
# We mount Tailscale Serve once at the root, pointing at Caddy (port 8083).
# Caddy then path-routes to the actual services (frontend, MCP, datasette,
# dozzle) — see config/Caddyfile.
#
# Why one mount, not per-path: tailscale serve --set-path strips the prefix
# before forwarding (unconditionally — see tailscale/tailscale
# ipn/ipnlocal/serve.go). That breaks any backend that needs the prefix
# preserved (MCP mounts its ASGI app at /mcp; Dozzle with DOZZLE_BASE=/logs
# expects /logs/* requests). Caddy preserves prefixes, so it owns the path
# routing and Tailscale just terminates HTTPS.
#
# Idempotent — wipes existing :443 config before reapplying. Tailscale
# persists this config across reboots, so this only needs to run once per
# host (or whenever the routing target changes).
#
# This script does NOT touch the legacy :4443 mount (MCP, pre-0.14.0).
# Decommission it manually once, post-migration:
#   ssh <vm> 'sudo tailscale serve --https=4443 off'

do_serve() {
    local target
    target="$(deploy_target)"

    info "Pointing Tailscale Serve at the Caddy router on ${target}..."
    run_deploy true 2>/dev/null \
        || error "Cannot SSH to ${target}"

    run_deploy_sudo "tailscale serve --https=443 off || true"
    run_deploy_sudo "tailscale serve --bg --https=443 http://127.0.0.1:8083"
    run_deploy_sudo "tailscale serve status"
}

# ==============================================================================
# PUSH-CREDS — push local credentials to server
# ==============================================================================

do_push_creds() {
    local target
    target="$(deploy_target)"

    [ -d creds ] || error "Missing creds/ directory"

    # Refresh Gemini OAuth creds from local machine
    if [ -f "${HOME}/.gemini/oauth_creds.json" ]; then
        info "Copying Gemini OAuth creds from ~/.gemini/ ..."
        mkdir -p creds/gemini
        cp "${HOME}/.gemini/oauth_creds.json"    creds/gemini/
        cp "${HOME}/.gemini/google_accounts.json" creds/gemini/ 2>/dev/null || true
        cp "${HOME}/.gemini/settings.json"        creds/gemini/ 2>/dev/null || true
    else
        warn "No ~/.gemini/oauth_creds.json found — run 'gemini' locally to authenticate first"
    fi

    info "Syncing credentials to ${target}..."
    run_deploy true 2>/dev/null \
        || error "Cannot SSH to ${target}"

    # Fix ownership if Docker auto-created creds/gemini/ as root
    run_deploy "sudo chown -R ${DEPLOY_USER}:${DEPLOY_USER} ~/${REMOTE_DIR}/creds/ 2>/dev/null" || true

    rsync -azv -e "ssh $(ssh_opts)" creds/ "${target}:~/${REMOTE_DIR}/creds/"

    info "Credentials synced."
}

# ==============================================================================
# PULL-DATA — archive local data/, snapshot prod DBs, sync to local
# ==============================================================================
# Refresh local Datasette dashboards against real production data.
# Archives the existing local data/ to data-<timestamp>.tar.gz first so
# nothing is lost.
#
# SQLite DBs run in journal_mode=WAL, so the .db file alone is stale between
# checkpoints (writes live in .db-wal until merged). A bare rsync of just .db
# would silently miss recent writes, and rsyncing all three files (.db,
# .db-wal, .db-shm) can race with an in-flight checkpoint and land an
# inconsistent triplet. SQLite's `.backup` API takes a consistent online
# snapshot — safe with active writers — so we snapshot remotely first, then
# pull the clean single-file copies.

do_pull_data() {
    local target
    target="$(deploy_target)"

    info "pull-data from ${target}"
    run_deploy true 2>/dev/null \
        || error "Cannot SSH to ${target}"

    # Sanity-check: python3 must exist on the remote (used for .backup below).
    # We deliberately don't depend on the `sqlite3` CLI binary — Python's
    # stdlib `sqlite3` module exposes the same online-backup API and python3
    # is preinstalled on every Ubuntu/Debian host, so no `apt install` step.
    run_deploy "command -v python3 >/dev/null" \
        || error "python3 not installed on ${target} — install via 'sudo apt install -y python3'"

    local id archive
    id="$(date +%Y%m%dT%H%M%S)"
    archive="data-${id}.tar.gz"

    # 1. Archive local data/ (skip if missing or empty)
    if [ -d data ] && [ -n "$(ls -A data 2>/dev/null)" ]; then
        info "Archiving local data/ → ${archive}"
        tar -czf "${archive}" data/
    else
        info "Local data/ missing or empty — skipping archive"
    fi
    rm -rf data
    mkdir -p data

    # 2. Snapshot the WAL-mode SQLite DBs on the remote into clean single-file
    #    copies under /tmp/db-snap-<id>, then sync those down. The Python
    #    stdlib `sqlite3.Connection.backup()` is the same online-backup API
    #    as the CLI's `.backup` command — consistent with active writers,
    #    merges .db + .db-wal, no checkpoint needed.
    local remote_snap_dir="/tmp/db-snap-${id}"
    # `<<-` strips leading TABS (not spaces — bash quirk) so the heredoc body
    # can be indented along with the surrounding function while Python sees
    # column-0 statements.
    local backup_py
    # NOTE: Use tabs to indent in following lines for formatting (not spaces)
    backup_py=$(cat <<-'PY'
			import sqlite3, sys
			src = sqlite3.connect(sys.argv[1])
			dst = sqlite3.connect(sys.argv[2])
			src.backup(dst)
			src.close()
			dst.close()
			PY
    )
    info "Snapshotting prod SQLite DBs → ${remote_snap_dir}"
    run_deploy "mkdir -p ${remote_snap_dir}"
    for db in raw_store.db sessions.db research.db; do
        run_deploy "python3 -c '${backup_py}' ~/${REMOTE_DIR}/data/${db} ${remote_snap_dir}/${db}"
        info "  ${db} ✓"
    done

    info "Pulling DB snapshots → local data/"
    rsync -avz -e "ssh $(ssh_opts)" \
        "${target}:${remote_snap_dir}/" "data/"

    info "Cleaning up remote snapshot dir"
    run_deploy "rm -rf ${remote_snap_dir}" || warn "Could not remove ${remote_snap_dir}"

    # 3. rsync auxiliary plain-file dirs (no WAL concern):
    #      - notes/ and research_output/ (small, occasionally useful)
    #    Everything else (chroma/, codebases/, *.tgz/.backup/.bak archives,
    #    emls/, etc.) is rebuildable, server-side-only, or pure backup weight
    #    and is excluded.
    info "Syncing notes/ + research_output/ → local data/"
    rsync -avz \
        --include='notes/' \
        --include='notes/**' \
        --include='research_output/' \
        --include='research_output/**' \
        --exclude='*' \
        -e "ssh $(ssh_opts)" \
        "${target}:~/${REMOTE_DIR}/data/" "data/"

    echo ""
    info "Done."
    [ -f "${archive}" ] && info "Backup: ${archive}"
}

# ==============================================================================
# Main
# ==============================================================================

cmd="${1:-}"
shift || true
case "${cmd}" in
    setup)     do_setup ;;
    deploy)    do_deploy "$@" ;;
    serve)     do_serve ;;
    push-creds) do_push_creds ;;
    pull-data) do_pull_data ;;
    *)         usage ;;
esac
