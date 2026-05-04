#!/usr/bin/env bash
# Bootstrap a Hetzner VPS: harden server, install Docker + Tailscale.
# Prerequisites:
#   - Server created on Hetzner cloud with SSH Key
#   - No Firewall configured
#
# Usage:
#   ./scripts/bootstrap-hcloud.sh                         # uses .env.deploy
#   ./scripts/bootstrap-hcloud.sh -i <key> -s user@ip     # override via flags
#
# Config is loaded from .env.deploy (create from .env.deploy.example).
# Flags -i and -s override .env.deploy values.
#
# Variables:
#   IDENTITY_FILE     Path to SSH private key (required)
#   HETZNER_SERVER    SSH target, e.g. root@89.167.19.115 (required)
#   DEPLOY_USER       Non-root user to create (default: deploy)
#   DEPLOY_PASSWORD   Sudo password for deploy user (required)
#   TAILSCALE_AUTHKEY Pre-authenticated key (skips interactive login)
#

set -euo pipefail

# --- Config ------------------------------------------------------------------

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

# Source deploy config if it exists
if [ -f "${SCRIPT_DIR}/../.env.deploy" ]; then
    set -a
    # shellcheck source=/dev/null
    source "${SCRIPT_DIR}/../.env.deploy"
    set +a
fi

: "${DEPLOY_USER:=deploy}"
: "${DEPLOY_PASSWORD:=}"
: "${TAILSCALE_AUTHKEY:=}"
IDENTITY_FILE="${IDENTITY_FILE:-}"
HETZNER_SERVER="${HETZNER_SERVER:-}"

# --- Helpers -----------------------------------------------------------------

info()  { printf "\033[1;34m==> %s\033[0m\n" "$*"; }
warn()  { printf "\033[1;33mWARN: %s\033[0m\n" "$*"; }
error() { printf "\033[1;31mERROR: %s\033[0m\n" "$*" >&2; exit 1; }

server_ip() { echo "${HETZNER_SERVER#*@}"; }

# SSH/SCP with identity file
ssh_opts() {
    local opts="-o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new"
    [ -n "$IDENTITY_FILE" ] && opts="$opts -i $IDENTITY_FILE -o IdentitiesOnly=yes"
    echo "$opts"
}

run_root() {
    ssh $(ssh_opts) "root@$(server_ip)" "$@"
}

scp_root() {
    scp -q $(ssh_opts) "$@"
}

# Resolve SSH public key from the identity file
get_ssh_pubkey() {
    local pub_file="${IDENTITY_FILE}.pub"
    [ -f "$pub_file" ] || error "Public key not found: ${pub_file}"
    cat "$pub_file"
}

# --- Argument parsing --------------------------------------------------------

while getopts "i:s:" opt; do
    case "$opt" in
        i) IDENTITY_FILE="$OPTARG" ;;
        s) HETZNER_SERVER="$OPTARG" ;;
        *) error "Unknown option: -$OPTARG" ;;
    esac
done
shift $((OPTIND - 1))

# --- Pre-flight checks -------------------------------------------------------

[ -n "$IDENTITY_FILE" ] || error "Identity file required: -i <path> (e.g. -i ~/.ssh/id_ed25519)"
[ -f "$IDENTITY_FILE" ] || error "Identity file not found: ${IDENTITY_FILE}"
[ -n "$HETZNER_SERVER" ] || error "Server required: -s <user@ip> (e.g. -s root@89.167.120.123)"
[ -n "$DEPLOY_PASSWORD" ] || error "Set DEPLOY_PASSWORD in .env.deploy"

preflight() {
    info "Connecting to $(server_ip)..."
    run_root true 2>/dev/null \
        || error "Cannot SSH to root@$(server_ip)"
}

# ==============================================================================
# Steps
# ==============================================================================

# Create or update a Hetzner Cloud firewall via hcloud CLI and apply it to the
# server. Allows SSH (22/tcp) and Tailscale (41641/udp) only. Runs locally
# (not on the server) — requires hcloud CLI authenticated.
step_hcloud_firewall() {
    info "Configuring Hetzner Cloud firewall..."

    command -v hcloud >/dev/null || error "hcloud CLI not found — install from https://github.com/hetznercloud/cli"

    local fw_name="hcloud-a-fw"
    local server_name
    server_name=$(hcloud server list -o noheader -o columns=name | head -1)
    [ -n "$server_name" ] || error "No server found in hcloud — check hcloud context"

    # Delete existing firewall if it exists (recreate with correct rules)
    if hcloud firewall describe "$fw_name" &>/dev/null; then
        info "Removing existing firewall: ${fw_name}..."
        # Remove from server first if applied
        hcloud firewall remove-from-resource "$fw_name" --type server --server "$server_name" 2>/dev/null || true
        hcloud firewall delete "$fw_name"
    fi

    info "Creating firewall: ${fw_name}..."
    hcloud firewall create --name "$fw_name"

    # SSH — allow from anywhere (Tailscale SSH will eventually replace this)
    hcloud firewall add-rule "$fw_name" \
        --direction in --protocol tcp --port 22 \
        --source-ips 0.0.0.0/0 --source-ips ::/0 \
        --description "SSH"

    # Tailscale WireGuard — allow from anywhere (UDP hole-punching needs this)
    hcloud firewall add-rule "$fw_name" \
        --direction in --protocol udp --port 41641 \
        --source-ips 0.0.0.0/0 --source-ips ::/0 \
        --description "Tailscale"

    info "Applying firewall to server: ${server_name}..."
    hcloud firewall apply-to-resource "$fw_name" --type server --server "$server_name"

    hcloud firewall describe "$fw_name"
    info "Done."
}


# Create a deploy user with sudo (password required), install the local SSH
# public key into their authorized_keys. Also installs base packages.
step_user() {
    info "Creating deploy user: ${DEPLOY_USER}..."
    local ssh_pubkey
    ssh_pubkey="$(get_ssh_pubkey)"

    # Use a non-quoted heredoc so variables are expanded locally before
    # being sent to the remote shell. This avoids SSH argument re-splitting
    # issues with the SSH public key (which contains spaces).
    run_root bash <<USEREOF
set -euo pipefail

NEW_USER="${DEPLOY_USER}"
NEW_PASS="${DEPLOY_PASSWORD}"
SSH_PUBKEY="${ssh_pubkey}"

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q curl git rsync

if id "\${NEW_USER}" &>/dev/null; then
    echo "    User \${NEW_USER} already exists."
else
    useradd -m -s /bin/bash "\${NEW_USER}"
    echo "    Created \${NEW_USER}."
fi

# Set password and add to sudo group
echo "\${NEW_USER}:\${NEW_PASS}" | chpasswd
usermod -aG sudo "\${NEW_USER}"
echo "    Password set, added to sudo group."

SSH_DIR="/home/\${NEW_USER}/.ssh"
mkdir -p "\${SSH_DIR}"
echo "\${SSH_PUBKEY}" >> "\${SSH_DIR}/authorized_keys"
sort -u "\${SSH_DIR}/authorized_keys" -o "\${SSH_DIR}/authorized_keys"
chmod 700 "\${SSH_DIR}"
chmod 600 "\${SSH_DIR}/authorized_keys"
chown -R "\${NEW_USER}:\${NEW_USER}" "\${SSH_DIR}"
echo "    SSH key installed for \${NEW_USER}."
USEREOF
    info "Done."
}


# Configure UFW: deny all incoming by default, allow only SSH (22/tcp)
# and Tailscale (41641/udp). No HTTP/HTTPS — access is via Tailscale only.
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


# Install and configure fail2ban for SSH brute-force protection.
# Bans IPs for 1 hour after 5 failed attempts within 10 minutes.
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


# Install Docker Engine + Compose plugin from Docker's official apt repo
# (not snap). Adds the deploy user to the docker group so they can run
# containers without sudo.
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


# Install Tailscale and enable Tailscale SSH (--ssh flag) for secure remote
# access without exposing port 22 publicly. Uses setup-tailscale.sh from
# this repo. Set TAILSCALE_AUTHKEY to skip interactive browser login.
step_tailscale() {
    info "Installing Tailscale..."

    local ts_env=""
    [ -n "$TAILSCALE_AUTHKEY" ] && ts_env="TAILSCALE_AUTHKEY=${TAILSCALE_AUTHKEY}"

    local remote_path="/tmp/setup-tailscale.sh"
    scp_root "$SCRIPT_DIR/setup-tailscale.sh" "root@$(server_ip):${remote_path}"
    run_root "chmod +x ${remote_path} && env TAILSCALE_FLAGS='--ssh' ${ts_env} bash ${remote_path}"

    info "Done."
}


# Enable Tailscale Serve. Mounts every HTTP-facing service under
# https://<vm-tailnet-host>/ at distinct path prefixes (/, /mcp, /datasette,
# /logs). Requires Tailscale to be installed and authenticated (step_tailscale).
step_tailscale_serve() {
    info "Configuring Tailscale Serve path mounts..."
    local remote_path="/tmp/setup-tailscale-serve.sh"
    scp_root "$SCRIPT_DIR/setup-tailscale-serve.sh" "root@$(server_ip):${remote_path}"
    run_root "chmod +x ${remote_path} && bash ${remote_path}"
    info "Done."
}


# Lock down sshd: disable root login and password auth, allow pubkey only,
# reduce max auth tries and login grace time. Backs up original config once.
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


# ==============================================================================
# Summary
# ==============================================================================

print_summary() {
    echo ""
    echo "========================================="
    echo " Bootstrap complete!"
    echo "========================================="
    echo ""
    echo " Server:      $(server_ip)"
    [ -n "${TS_IP:-}" ] && echo " Tailscale:   ${TS_IP}"
    echo " Deploy user: ${DEPLOY_USER}"
    echo " SSH:         ssh ${DEPLOY_USER}@$(server_ip)"
    [ -n "${TS_IP:-}" ] && echo "              ssh ${DEPLOY_USER}@${TS_IP}  (via Tailscale)"
    echo ""
    echo " Firewall:    SSH (22) + Tailscale (41641) only"
    echo " fail2ban:    active"
    echo ""
}

# ==============================================================================
# Main — runs all steps in order. Comment out any step to skip it.
# ==============================================================================

# step_hcloud_firewall  # runs locally via hcloud CLI — must come before SSH steps
preflight
step_user
step_firewall
step_fail2ban
step_docker
step_tailscale
# step_tailscale_serve  # enable Tailscale Serve for HTTPS access
step_harden           # must be last — disables root login
print_summary
