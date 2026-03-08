#!/usr/bin/env bash
# Generate SSL certs for the Pi using mkcert (local CA).
#
# Usage: ./scripts/generate-local-ca-cert.sh
#
# Generates certs signed by mkcert's local CA for the Pi's IP address.
# Run this once before deploying, or again if the Pi's IP changes.

set -euo pipefail

PI="${PI:-rpi-a}"
CERT_FILE="creds/pi-cert.pem"
KEY_FILE="creds/pi-key.pem"

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

# Checks

command -v mkcert >/dev/null || \
  error "mkcert not found — install with: brew install mkcert"

ssh -q -o ConnectTimeout=5 "$PI" true 2>/dev/null || \
  error "Cannot SSH to $PI"

[ -d creds ] || error "Missing creds/ directory — run from project root"

if [ -f "$CERT_FILE" ] && [ -f "$KEY_FILE" ]; then
    info "SSL certs already exist at $CERT_FILE and $KEY_FILE"
    info "Delete them first to regenerate."
    exit 0
fi

# Main Steps

PI_IP=$(ssh "$PI" "hostname -I | awk '{print \$1}'")
[ -n "$PI_IP" ] || error "Could not resolve Pi IP address"

info "Generating SSL certs for $PI_IP..."
mkcert -cert-file "$CERT_FILE" -key-file "$KEY_FILE" "$PI_IP" localhost 127.0.0.1

info "Certs saved to $CERT_FILE and $KEY_FILE"
info "To trust on mobile devices, copy the root CA to the device:"
info "  CA location: $(mkcert -CAROOT)/rootCA.pem"
info "  iOS: Settings → Profile Downloaded → Install → Certificate Trust Settings → enable"
info "  Android: Settings → Security → Install from storage"
