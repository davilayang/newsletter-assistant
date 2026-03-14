#!/usr/bin/env bash
# Bootstrap a Hetzner VPS: harden server, install Docker + Tailscale.
#
# Usage:
#   ./scripts/bootstrap-hetzner.sh all                # run all steps
#   ./scripts/bootstrap-hetzner.sh user               # create deploy user + SSH key
#   ./scripts/bootstrap-hetzner.sh harden             # harden SSH config
#   ./scripts/bootstrap-hetzner.sh firewall           # configure UFW
#   ./scripts/bootstrap-hetzner.sh fail2ban           # install + configure fail2ban
#   ./scripts/bootstrap-hetzner.sh docker             # install Docker Engine + Compose
#   ./scripts/bootstrap-hetzner.sh tailscale          # install Tailscale with SSH
#
# Required env vars:
#   HETZNER_SERVER    SSH target, e.g. root@89.167.120.123
#
# Optional env vars:
#   DEPLOY_USER       Non-root user to create (default: deploy)
#   TAILSCALE_AUTHKEY Pre-authenticated key (skips interactive login)

set -euo pipefail

# --- Config ------------------------------------------------------------------

HETZNER_SERVER="${HETZNER_SERVER:-}"
DEPLOY_USER="${DEPLOY_USER:-deploy}"
TAILSCALE_AUTHKEY="${TAILSCALE_AUTHKEY:-}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# --- Helpers -----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
warn()  { printf "\033[1;33mWARN: %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

usage() {
    sed -n '2,/^$/s/^# //p' "$0"
    exit 1
}

server_ip() { echo "${HETZNER_SERVER#*@}"; }

run_root() {
    ssh -o ConnectTimeout=10 "root@$(server_ip)" "$@"
}

# Resolve local SSH public key
get_ssh_pubkey() {
    local pubkey=""
    for key_file in ~/.ssh/id_ed25519.pub ~/.ssh/id_rsa.pub; do
        if [ -f "$key_file" ]; then
            pubkey=$(cat "$key_file")
            break
        fi
    done
    [ -n "$pubkey" ] || error "No SSH public key found (~/.ssh/id_ed25519.pub or ~/.ssh/id_rsa.pub)"
    echo "$pubkey"
}

# --- Pre-flight checks -------------------------------------------------------

[ -n "$HETZNER_SERVER" ] || error "Set HETZNER_SERVER (e.g. root@89.167.120.123)"

preflight() {
    info "Connecting to $(server_ip)..."
    ssh -o ConnectTimeout=10 "root@$(server_ip)" true 2>/dev/null \
        || error "Cannot SSH to root@$(server_ip)"
}

# ==============================================================================
# Steps
# ==============================================================================

step_user() {
    info "Creating deploy user: ${DEPLOY_USER}..."
    local ssh_pubkey
    ssh_pubkey="$(get_ssh_pubkey)"

    run_root bash -s "$DEPLOY_USER" "$ssh_pubkey" <<'EOF'
set -euo pipefail
NEW_USER="$1"; SSH_PUBKEY="$2"

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q curl git rsync

if id "${NEW_USER}" &>/dev/null; then
    echo "    User ${NEW_USER} already exists."
else
    useradd -m -s /bin/bash "${NEW_USER}"
    echo "    Created ${NEW_USER}."
fi

SSH_DIR="/home/${NEW_USER}/.ssh"
mkdir -p "${SSH_DIR}"
echo "${SSH_PUBKEY}" >> "${SSH_DIR}/authorized_keys"
sort -u "${SSH_DIR}/authorized_keys" -o "${SSH_DIR}/authorized_keys"
chmod 700 "${SSH_DIR}"
chmod 600 "${SSH_DIR}/authorized_keys"
chown -R "${NEW_USER}:${NEW_USER}" "${SSH_DIR}"
echo "    SSH key installed for ${NEW_USER}."
EOF
    info "Done."
}

step_harden() {
    info "Hardening SSH..."

    run_root bash <<'EOF'
set -euo pipefail
SSHD_CONFIG="/etc/ssh/sshd_config"
[ -f "${SSHD_CONFIG}.bak" ] || cp "${SSHD_CONFIG}" "${SSHD_CONFIG}.bak"

apply() {
    local key="$1" value="$2"
    if grep -qE "^#?${key}" "${SSHD_CONFIG}"; then
        sed -i "s|^#\?${key}.*|${key} ${value}|" "${SSHD_CONFIG}"
    else
        echo "${key} ${value}" >> "${SSHD_CONFIG}"
    fi
}

apply "PermitRootLogin"        "no"
apply "PasswordAuthentication" "no"
apply "PubkeyAuthentication"   "yes"
apply "X11Forwarding"          "no"
apply "AllowAgentForwarding"   "no"
apply "MaxAuthTries"           "3"
apply "LoginGraceTime"         "30"

sshd -t && systemctl restart ssh
echo "    SSH hardened."
EOF
    info "Done."
}

step_firewall() {
    info "Configuring UFW..."

    run_root bash <<'EOF'
set -euo pipefail
apt-get install -y -q ufw

ufw --force reset
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp    comment "SSH"
ufw allow 41641/udp comment "Tailscale"
ufw --force enable
ufw status verbose
EOF
    info "Done."
}

step_fail2ban() {
    info "Installing fail2ban..."

    run_root bash <<'EOF'
set -euo pipefail
apt-get install -y -q fail2ban

cat > /etc/fail2ban/jail.local <<'F2B'
[DEFAULT]
bantime  = 1h
findtime = 10m
maxretry = 5

[sshd]
enabled  = true
port     = ssh
logpath  = %(sshd_log)s
backend  = %(sshd_backend)s
F2B

systemctl enable fail2ban
systemctl restart fail2ban
echo "    fail2ban active."
EOF
    info "Done."
}

step_docker() {
    info "Installing Docker..."

    run_root bash -s "$DEPLOY_USER" <<'EOF'
set -euo pipefail
NEW_USER="$1"

if command -v docker &>/dev/null; then
    echo "    Docker already installed: $(docker --version)"
else
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y -q ca-certificates gnupg
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
        | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    chmod a+r /etc/apt/keyrings/docker.gpg

    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
        > /etc/apt/sources.list.d/docker.list

    apt-get update -q
    apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-compose-plugin
fi

usermod -aG docker "${NEW_USER}"
systemctl enable docker
echo "    Docker installed, ${NEW_USER} added to docker group."
EOF
    info "Done."
}

step_tailscale() {
    info "Installing Tailscale..."

    local ts_env=""
    [ -n "$TAILSCALE_AUTHKEY" ] && ts_env="TAILSCALE_AUTHKEY=${TAILSCALE_AUTHKEY}"

    local remote_path="/tmp/setup-tailscale.sh"
    scp -q "$SCRIPT_DIR/setup-tailscale.sh" "root@$(server_ip):${remote_path}"
    run_root "chmod +x ${remote_path} && env TAILSCALE_FLAGS='--ssh' ${ts_env} bash ${remote_path}"

    info "Done."
}

# ==============================================================================
# Summary
# ==============================================================================

print_summary() {
    local ts_ip
    ts_ip=$(run_root "tailscale ip -4 2>/dev/null" || true)

    echo ""
    echo "========================================="
    echo " Bootstrap complete!"
    echo "========================================="
    echo ""
    echo " Server:      $(server_ip)"
    [ -n "$ts_ip" ] && echo " Tailscale:   ${ts_ip}"
    echo " Deploy user: ${DEPLOY_USER}"
    echo " SSH:         ssh ${DEPLOY_USER}@$(server_ip)"
    [ -n "$ts_ip" ] && echo "              ssh ${DEPLOY_USER}@${ts_ip}  (via Tailscale)"
    echo ""
    echo " Firewall:    SSH (22) + Tailscale (41641) only"
    echo " fail2ban:    active"
    echo ""
    echo " Next step:"
    echo "   ./scripts/deploy-hetzner.sh setup"
    echo ""
    echo " IMPORTANT: verify SSH access as ${DEPLOY_USER} before closing this session."
}

# ==============================================================================
# Main
# ==============================================================================

case "${1:-}" in
    all)
        preflight
        step_user
        step_harden
        step_firewall
        step_fail2ban
        step_docker
        step_tailscale
        print_summary
        ;;
    user)      preflight; step_user ;;
    harden)    preflight; step_harden ;;
    firewall)  preflight; step_firewall ;;
    fail2ban)  preflight; step_fail2ban ;;
    docker)    preflight; step_docker ;;
    tailscale) preflight; step_tailscale ;;
    *)         usage ;;
esac
