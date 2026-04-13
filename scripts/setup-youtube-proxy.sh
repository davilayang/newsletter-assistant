#!/usr/bin/env bash
# setup-youtube-proxy.sh — Install microsocks SOCKS5 proxy on Raspberry Pi
#
# YouTube blocks transcript requests from cloud IPs. This sets up a lightweight
# SOCKS5 proxy on the Pi (home IP) so the server can route YouTube traffic
# through Tailscale.
#
# Usage:
#   ssh pi@<ip> 'bash -s' < scripts/setup-youtube-proxy.sh   # remote install
#   sudo bash scripts/setup-youtube-proxy.sh                  # on the Pi directly
#
# Options (env vars):
#   PROXY_PORT=1080   Port for the SOCKS5 proxy (default: 1080)
#
# After running:
#   1. Get the Pi's Tailscale IP:  tailscale ip -4
#   2. Add to server .env:  YOUTUBE_PROXY_URL=socks5://<tailscale-ip>:1080
#   3. Verify from server:  curl --socks5 <tailscale-ip>:1080 https://ifconfig.me

set -euo pipefail

PROXY_PORT="${PROXY_PORT:-1080}"

echo "==> Installing microsocks..."
if command -v microsocks &>/dev/null; then
    echo "    microsocks already installed"
else
    sudo apt-get update -qq
    sudo apt-get install -y -qq microsocks
fi

echo "==> Creating systemd service (port ${PROXY_PORT})..."
sudo tee /etc/systemd/system/microsocks.service >/dev/null <<EOF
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

echo "==> Enabling and starting microsocks..."
sudo systemctl daemon-reload
sudo systemctl enable microsocks
sudo systemctl restart microsocks

echo "==> Checking status..."
if sudo systemctl is-active --quiet microsocks; then
    echo "    ✓ microsocks running on port ${PROXY_PORT}"
else
    echo "    ✗ microsocks failed to start"
    sudo systemctl status microsocks --no-pager
    exit 1
fi

TAILSCALE_IP=$(tailscale ip -4 2>/dev/null || echo "<not available>")
echo ""
echo "==> Done! Add to your server .env:"
echo "    YOUTUBE_PROXY_URL=socks5://${TAILSCALE_IP}:${PROXY_PORT}"
