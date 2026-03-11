#!/usr/bin/env bash
# Deploy newsletter-assistant to Raspberry Pi.
#
# Usage:
#   ./scripts/deploy-pi.sh setup                # one-time: create dir, copy files, prompt .env
#   ./scripts/deploy-pi.sh deploy               # build, transfer images, sync config, restart
#   ./scripts/deploy-pi.sh deploy --no-images   # sync config + restart only
#
# Assumes Docker Engine + Compose plugin are already installed on the Pi.
# Set PI env var or edit the default below.
#
# For SSL certs, run ./scripts/generate-local-ca-cert.sh first.
#
# For frequent deploys, consider switching to a Docker registry
# on the Pi for layer-level dedup (only changed layers are transferred).

set -euo pipefail

PI="${PI:-rpi-a}" # e.g. user@ip-address
PI_DIR="~/newsletter-assistant"
SERVICES="frontend agent"
HTTP_PORT=9000

# --- Helpers ----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

usage() {
    sed -n '2,/^$/s/^# //p' "$0"
    exit 1
}

sync_files() {
    info "Syncing files to Pi..."
    rsync -azv \
        .env.example \
        docker-compose.yml \
        "$PI:$PI_DIR/"
    rsync -azv creds/  "$PI:$PI_DIR/creds/"
    rsync -azv config/ "$PI:$PI_DIR/config/"
}

build_and_transfer() {
    info "Building images locally..."
    DOCKER_USER=local docker compose build $SERVICES

    # Kill any leftover HTTP server from a previous run
    lsof -ti :"$HTTP_PORT" 2>/dev/null | xargs kill 2>/dev/null || true

    MAC_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null) \
        || error "Cannot determine local IP"

    info "Transferring images to Pi ($PI)..."
    TRANSFER_DIR=$(mktemp -d /tmp/docker-images-XXXXXXXX)

    for svc in $SERVICES; do
        info "Saving local/newsletter-${svc}:latest..."
        docker save "local/newsletter-${svc}:latest" > "$TRANSFER_DIR/${svc}.tar"
    done

    python3 -m http.server "$HTTP_PORT" --directory "$TRANSFER_DIR" &>/dev/null &
    HTTP_PID=$!

    for svc in $SERVICES; do
        info "Sending ${svc} to Pi via HTTP ($MAC_IP:$HTTP_PORT)..."
        ssh "$PI" "curl -f --progress-bar http://$MAC_IP:$HTTP_PORT/${svc}.tar | docker load -q"
    done

    kill "$HTTP_PID" 2>/dev/null
    rm -rf "$TRANSFER_DIR"
}

# --- Pre-flight checks ------------------------------------------------------

command -v docker >/dev/null || error "docker not found"
ssh -q -o ConnectTimeout=5 "$PI" true 2>/dev/null || error "Cannot SSH to $PI"
ssh "$PI" "command -v curl >/dev/null" 2>/dev/null || \
    error "curl not found on Pi — install with: sudo apt install curl"

for f in .env.example docker-compose.yml; do
    [ -f "$f" ] || error "Missing $f — run from project root"
done
[ -d creds ] || error "Missing creds/ directory"
[ -d config ] || error "Missing config/ directory"

# --- Subcommands ------------------------------------------------------------

case "${1:-}" in
    setup)
        ssh "$PI" "mkdir -p $PI_DIR"
        sync_files
        info "Setup complete. Add .env using .env.example on the Pi before deploying:"
        info "  ssh $PI 'nano $PI_DIR/.env'"
        ;;

    deploy)
        ssh "$PI" "[ -f $PI_DIR/.env ]" || \
            error ".env not found on Pi — run 'setup' first"

        if [ "${2:-}" != "--no-images" ]; then
            build_and_transfer
        else
            info "Skipping image build & transfer (--no-images)"
        fi

        sync_files

        # NOTE: To add memory limits on Pi (2 GB RAM), add to Pi's .env:
        #   MEM_FRONTEND=256M
        #   MEM_AGENT=512M
        # and add deploy.resources.limits.memory to docker-compose.yml

        info "Starting containers on Pi..."
        ssh "$PI" "cd $PI_DIR && \
            DOCKER_USER=local docker compose up -d --force-recreate"

        info "Building & transferring sqlite-web image..."
        DOCKER_USER=local docker compose --profile tools build sqlite-web-raw
        TRANSFER_DIR=$(mktemp -d /tmp/docker-images-XXXXXXXX)
        docker save "local/sqlite-web:latest" > "$TRANSFER_DIR/sqlite-web.tar"
        lsof -ti :"$HTTP_PORT" 2>/dev/null | xargs kill 2>/dev/null || true
        MAC_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null)
        python3 -m http.server "$HTTP_PORT" --directory "$TRANSFER_DIR" &>/dev/null &
        HTTP_PID=$!
        ssh "$PI" "curl -f --progress-bar http://$MAC_IP:$HTTP_PORT/sqlite-web.tar | docker load -q"
        kill "$HTTP_PID" 2>/dev/null
        rm -rf "$TRANSFER_DIR"

        info "Starting sqlite-web browsers on Pi..."
        ssh "$PI" "cd $PI_DIR && \
            DOCKER_USER=local docker compose --profile tools up -d sqlite-web-raw sqlite-web-sessions"

        PI_IP="${PI#*@}"
        info "Deployed! Access at https://${PI_IP}:8080"
        info "SQLite browsers: http://${PI_IP}:8081 (articles) / http://${PI_IP}:8082 (sessions)"
        ;;

    *)
        usage
        ;;
esac
