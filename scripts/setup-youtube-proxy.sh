#!/usr/bin/env bash
# setup-youtube-proxy.sh — Install microsocks SOCKS5 proxy on Raspberry Pi
#
# YouTube blocks transcript requests from cloud IPs. This sets up a lightweight
# SOCKS5 proxy on the Pi (home IP) so the server can route YouTube traffic
# through Tailscale.
#
# Usage (run from your Mac):
#   ./scripts/setup-youtube-proxy.sh [install|status|test]
#
# Config is loaded from .env.deploy (PI variable).
# Set PI_PROXY_PORT in .env.deploy to override port (default: 1080).

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

if [ -f "${PROJECT_DIR}/.env.deploy" ]; then
    # shellcheck disable=SC1091
    source "${PROJECT_DIR}/.env.deploy"
fi

PI="${PI:?Set PI in .env.deploy (e.g. PI=user@hostname)}"
PROXY_PORT="${PI_PROXY_PORT:-1080}"

# --- Helpers ----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
ok()    { printf "\033[1;32m    ✓ %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

remote() { ssh -T "$PI" "$@"; }

usage() {
    sed -n '2,/^$/s/^# //p' "$0"
    exit 1
}

# --- Commands ---------------------------------------------------------------

cmd_install() {
    info "Installing microsocks on ${PI}..."
    remote "command -v microsocks &>/dev/null && echo '    already installed' || \
        (sudo apt-get update -qq && sudo apt-get install -y -qq microsocks)"

    info "Creating systemd service (port ${PROXY_PORT})..."
    remote "sudo tee /etc/systemd/system/microsocks.service >/dev/null" <<EOF
[Unit]
Description=microsocks SOCKS5 proxy (YouTube transcript proxy)
After=network.target tailscaled.service

[Service]
ExecStart=/usr/bin/microsocks -p ${PROXY_PORT}
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

    info "Enabling and starting microsocks..."
    remote "sudo systemctl daemon-reload && sudo systemctl enable microsocks && sudo systemctl restart microsocks"

    cmd_status
}

cmd_status() {
    info "Checking microsocks on ${PI}..."
    if remote "systemctl is-active --quiet microsocks"; then
        ok "microsocks running on port ${PROXY_PORT}"
    else
        error "microsocks not running — check: ssh ${PI} 'systemctl status microsocks'"
    fi

    TAILSCALE_IP=$(remote "tailscale ip -4 2>/dev/null" || echo "<not available>")
    echo ""
    info "Add to your server .env:"
    echo "    YOUTUBE_PROXY_URL=socks5://${TAILSCALE_IP}:${PROXY_PORT}"
}

cmd_test() {
    TAILSCALE_IP=$(remote "tailscale ip -4 2>/dev/null" || error "Could not get Tailscale IP")

    info "Testing proxy at ${TAILSCALE_IP}:${PROXY_PORT}..."
    PUBLIC_IP=$(curl -s --max-time 10 --socks5 "${TAILSCALE_IP}:${PROXY_PORT}" https://ifconfig.me 2>/dev/null)

    if [ -n "$PUBLIC_IP" ]; then
        ok "Proxy works — traffic exits via ${PUBLIC_IP}"
    else
        error "Proxy test failed — is microsocks running? Try: $0 status"
    fi
}

# --- Main -------------------------------------------------------------------

case "${1:-install}" in
    install) cmd_install ;;
    status)  cmd_status  ;;
    test)    cmd_test    ;;
    *)       usage       ;;
esac
