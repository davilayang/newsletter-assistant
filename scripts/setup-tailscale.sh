#!/usr/bin/env bash
# setup-tailscale.sh — Install and configure Tailscale on a Raspberry Pi
#
# Usage:
#   ssh pi@<ip> 'bash -s' < scripts/setup-tailscale.sh           # remote install
#   sudo bash scripts/setup-tailscale.sh                          # on the Pi directly
#
# Options (env vars):
#   TAILSCALE_AUTHKEY=tskey-auth-...   Pre-authenticated key (skips interactive login)
#   TAILSCALE_FLAGS="--ssh"            Extra flags for `tailscale up` (default: --ssh)
#
# What this script does:
#   1. Installs Tailscale via the official install script
#   2. Enables and starts the tailscaled service
#   3. Runs `tailscale up` (interactive or with an auth key)
#   4. Prints the assigned Tailscale IP

set -euo pipefail

# ── Helpers ──────────────────────────────────────────────────────────────────

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

# ── Pre-flight ───────────────────────────────────────────────────────────────

if [[ $EUID -ne 0 ]]; then
  error "This script must be run as root (use sudo)."
fi

command -v curl >/dev/null || {
  info "Installing curl..."
  apt-get update -q && apt-get install -y -q curl
}

# ── 1. Install Tailscale ────────────────────────────────────────────────────

if command -v tailscale >/dev/null; then
  info "Tailscale already installed: $(tailscale version | head -1)"
else
  info "Installing Tailscale..."
  curl -fsSL https://tailscale.com/install.sh | sh
fi

# ── 2. Enable and start tailscaled ──────────────────────────────────────────

info "Enabling tailscaled service..."
systemctl enable --now tailscaled
systemctl is-active --quiet tailscaled || error "tailscaled failed to start"

# ── 3. Authenticate ─────────────────────────────────────────────────────────

TAILSCALE_FLAGS="${TAILSCALE_FLAGS:---ssh}"

if [[ -n "${TAILSCALE_AUTHKEY:-}" ]]; then
  info "Authenticating with auth key..."
  tailscale up --authkey="${TAILSCALE_AUTHKEY}" ${TAILSCALE_FLAGS}
else
  info "Starting interactive login (open the URL below in a browser)..."
  tailscale up ${TAILSCALE_FLAGS}
fi

# ── 4. Verify ────────────────────────────────────────────────────────────────

TS_IP=$(tailscale ip -4 2>/dev/null || echo "unknown")
TS_HOSTNAME=$(tailscale status --json 2>/dev/null | grep -o '"Self":{[^}]*}' | grep -o '"HostName":"[^"]*"' | cut -d'"' -f4 || hostname)

echo ""
echo "========================================="
echo " Tailscale setup complete!"
echo "========================================="
echo ""
echo " Tailscale IP:   ${TS_IP}"
echo " Hostname:       ${TS_HOSTNAME}"
echo " SSH enabled:    $(echo "${TAILSCALE_FLAGS}" | grep -q -- '--ssh' && echo 'yes' || echo 'no')"
echo ""
echo " You can now reach this Pi at:"
echo "   ssh ${TS_HOSTNAME}    (via Tailscale MagicDNS)"
echo "   ssh ${TS_IP}"
echo ""
