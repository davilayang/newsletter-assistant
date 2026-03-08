#!/usr/bin/env bash
# Deploy newsletter-assistant to Raspberry Pi.
#
# Usage:
#   Fresh deploy:   ./scripts/deploy-pi.sh
#   After changes:  ./scripts/deploy-pi.sh
#
# Assumes Docker Engine + Compose plugin are already installed on the Pi.
# Set PI env var or edit the default below.
#
# For SSL certs, run ./scripts/generate-local-ca-cert.sh first.

set -euo pipefail

PI="${PI:-rpi-a}" # e.g. user@ip-address
PI_DIR="~/newsletter-assistant"
SERVICES="frontend agent"
HTTP_PORT=9000

# --- Helpers ----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

# For frequent deploys, consider switching to a Docker registry
# on the Pi for layer-level dedup (only changed layers are transferred).

# --- Pre-flight checks ------------------------------------------------------

command -v docker >/dev/null || error "docker not found"
MAC_IP=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null) \
    || error "Cannot determine local IP"
ssh -q -o ConnectTimeout=5 "$PI" true 2>/dev/null || error "Cannot SSH to $PI"
ssh "$PI" "command -v curl >/dev/null" 2>/dev/null || \
  error "curl not found on Pi — install with: sudo apt install curl"

for f in .env.example docker-compose.yml; do
    [ -f "$f" ] || error "Missing $f — run from project root"
done
[ -d creds ] || error "Missing creds/ directory"
[ -d config ] || error "Missing config/ directory"

# --- 1. Build images -------------------------------------------------------

info "Building images locally..."
DOCKER_USER=local docker compose build $SERVICES

# --- 2. Transfer images to Pi via HTTP --------------------------------------
# Saves images to a temp dir, serves over HTTP (avoids SSH encryption overhead
# on Pi's CPU), then cleans up.

# Kill any leftover HTTP server from a previous run
lsof -ti :"$HTTP_PORT" 2>/dev/null | xargs -r kill 2>/dev/null

info "Transferring images to Pi ($PI)..."
TRANSFER_DIR=$(mktemp -d /tmp/docker-images-XXXXXXXX)

for svc in $SERVICES; do
    info "Saving local/newsletter-${svc}:latest to tar file..."
    docker save "local/newsletter-${svc}:latest" > "$TRANSFER_DIR/${svc}.tar"
done

python3 -m http.server "$HTTP_PORT" --directory "$TRANSFER_DIR" &>/dev/null &
HTTP_PID=$!

for svc in $SERVICES; do
    info "Sending ${svc} to Pi via HTTP ($MAC_IP:$HTTP_PORT)..."
    echo $MAC_IP
    echo $HTTP_PORT
    echo $svc
    ssh "$PI" "curl -f --progress-bar http://$MAC_IP:$HTTP_PORT/${svc}.tar | docker load -q"
done

kill "$HTTP_PID" 2>/dev/null
rm -rf "$TRANSFER_DIR"

# --- 3. Sync config & credentials -------------------------------------------

info "Syncing files to Pi..."
ssh "$PI" "mkdir -p $PI_DIR"

rsync -avz -v \
    .env.example \
    docker-compose.yml \
    "$PI:$PI_DIR/"

rsync -avz -v creds/  "$PI:$PI_DIR/creds/"
rsync -avz -v config/ "$PI:$PI_DIR/config/"

# --- 4. Check .env on Pi ----------------------------------------------------

if ! ssh "$PI" "[ -f $PI_DIR/.env ]"; then
    info "No .env found on Pi. Creating from .env.example..."
    ssh "$PI" "cp $PI_DIR/.env.example $PI_DIR/.env"
    info "Edit the .env on Pi to add credentials before starting:"
    info "  ssh $PI 'nano $PI_DIR/.env'"
    info "Then re-run this script."
    exit 0
fi

# --- 5. Deploy on Pi --------------------------------------------------------

# NOTE: To add memory limits on Pi (2 GB RAM), add to Pi's .env:
#   MEM_FRONTEND=256M
#   MEM_AGENT=512M
# and add deploy.resources.limits.memory: ${MEM_FRONTEND} / ${MEM_AGENT} to docker-compose.yml

info "Starting containers on Pi..."
ssh "$PI" "cd $PI_DIR && \
    DOCKER_USER=local docker compose up -d --force-recreate"

# --- Done -------------------------------------------------------------------

PI_IP="${PI#*@}"
info "Deployed! Access at https://${PI_IP}:8080"
