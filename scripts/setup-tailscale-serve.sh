#!/usr/bin/env bash
# setup-tailscale-serve.sh — Configure Tailscale Serve mounts for newsletter-assistant.
#
# Mounts every HTTP-facing service on https://<vm-tailnet-host>/ (port 443)
# at distinct path prefixes. Idempotent — wipes any existing 443/4443 mounts
# before reapplying.
#
# Usage:
#   sudo bash scripts/setup-tailscale-serve.sh
#
# Run on the VM after `docker compose up`. The Tailscale serve config persists
# across reboots (stored by tailscaled), so this script only needs to run once
# per host (or after changing the layout).

set -euo pipefail

# Tear down any prior mounts so re-runs are clean.
sudo tailscale serve --https=443  off || true
sudo tailscale serve --https=4443 off || true

# Path mounts — Tailscale Serve uses longest-prefix routing, so `/` is the
# catch-all (frontend) and explicit prefixes peel off first.
sudo tailscale serve --bg --https=443 --set-path=/          http://127.0.0.1:8080
sudo tailscale serve --bg --https=443 --set-path=/mcp       http://127.0.0.1:8082
sudo tailscale serve --bg --https=443 --set-path=/datasette http://127.0.0.1:8081
sudo tailscale serve --bg --https=443 --set-path=/logs      http://127.0.0.1:9999

sudo tailscale serve status
