#!/usr/bin/env bash
# Deploy newsletter-assistant to Raspberry Pi.
#
# Usage:
#   Fresh deploy:   ./scripts/deploy-pi.sh
#   After changes:  ./scripts/deploy-pi.sh
#
# Assumes Docker Engine + Compose plugin are already installed on the Pi.
# Set PI env var or edit the default below.

set -euo pipefail

PI="${PI:-rpi-a}"
PI_DIR="~/newsletter-assistant"
SERVICES="frontend agent"
CERT_FILE="creds/pi-cert.pem"
KEY_FILE="creds/pi-key.pem"
HTTP_PORT=9000

# --- Helpers ----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

# Transfer a docker image to the Pi via HTTP (uncompressed).
#
# For frequent deploys, consider switching to a Docker registry
# on the Pi for layer-level dedup (only changed layers are transferred):
#
transfer_image() {
    local image="$1"
    local tmpfile
    tmpfile=$(mktemp /tmp/docker-image-XXXXXX.tar)

    info "Saving $image..."
    docker save "$image" > "$tmpfile"

    # Serve the file over HTTP (background, killed after download)
    local serve_dir
    serve_dir=$(dirname "$tmpfile")
    local filename
    filename=$(basename "$tmpfile")
    python3 -m http.server "$HTTP_PORT" --directory "$serve_dir" &>/dev/null &
    local http_pid=$!

    local mac_ip
    mac_ip=$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null) \
        || { kill "$http_pid" 2>/dev/null; rm -f "$tmpfile"; error "Cannot determine local IP"; }

    info "Transferring $image to Pi via HTTP ($mac_ip:$HTTP_PORT)..."
    ssh "$PI" "curl -sf http://$mac_ip:$HTTP_PORT/$filename | docker load -q"

    kill "$http_pid" 2>/dev/null
    rm -f "$tmpfile"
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

# --- 1. Generate SSL certs (if missing) -------------------------------------

if [ ! -f "$CERT_FILE" ] || [ ! -f "$KEY_FILE" ]; then
    command -v mkcert >/dev/null || error "mkcert not found — install with: brew install mkcert"
    PI_IP=$(ssh "$PI" "hostname -I | awk '{print \$1}'")
    [ -n "$PI_IP" ] || error "Could not resolve Pi IP address"
    info "Generating SSL certs for $PI_IP..."
    mkcert -cert-file "$CERT_FILE" -key-file "$KEY_FILE" "$PI_IP" localhost 127.0.0.1
    info "Certs saved to $CERT_FILE and $KEY_FILE"
    info "Remember to uncomment SSL_CERTFILE and SSL_KEYFILE in .env"
    info "To trust on mobile devices, copy the root CA to the device:"
    info "  CA location: $(mkcert -CAROOT)/rootCA.pem"
    info "  iOS: Settings → Profile Downloaded → Install → Certificate Trust Settings → enable"
    info "  Android: Settings → Security → Install from storage"
else
    info "SSL certs already exist, skipping generation"
fi

# --- 2. Build images -------------------------------------------------------

info "Building images locally..."
DOCKER_USER=local docker compose build $SERVICES

# --- 3. Transfer images to Pi -----------------------------------------------

info "Transferring images to Pi ($PI)..."
for svc in $SERVICES; do
    image="local/newsletter-${svc}:latest"
    transfer_image "$image"
done

# --- 4. Sync config & credentials -------------------------------------------

info "Syncing files to Pi..."
ssh "$PI" "mkdir -p $PI_DIR"

rsync -avz -v \
    .env.example \
    docker-compose.yml \
    "$PI:$PI_DIR/"

# Prompt user to create .env on Pi if it doesn't exist
if ! ssh "$PI" "[ -f $PI_DIR/.env ]"; then
    info "No .env found on Pi. Creating from .env.example..."
    ssh "$PI" "cp $PI_DIR/.env.example $PI_DIR/.env"
    info "Edit the .env on Pi to add credentials before starting:"
    info "  ssh $PI 'nano $PI_DIR/.env'"
fi

rsync -avz -v creds/  "$PI:$PI_DIR/creds/"
rsync -avz -v config/ "$PI:$PI_DIR/config/"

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
