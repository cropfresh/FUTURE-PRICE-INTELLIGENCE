#!/usr/bin/env bash
# CropFresh FPI — first-boot setup for a fresh Ubuntu 24.04 VM on Nirvana Labs.
#
# Run on the VM after cloning the repo:
#   sudo bash deploy/nirvana/bootstrap.sh
#
# Idempotent enough to re-run: it skips an existing swapfile, keeps Docker's
# config, and only adds packages/repos that are missing. It does NOT open or
# close cloud firewall ports — do that in the Nirvana dashboard (see the guide).
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
    echo "run this script with sudo" >&2
    exit 1
fi

DEPLOY_USER="${SUDO_USER:-ubuntu}"
if ! id "$DEPLOY_USER" >/dev/null 2>&1; then
    echo "user $DEPLOY_USER does not exist; set DEPLOY_USER=..." >&2
    exit 1
fi

export DEBIAN_FRONTEND=noninteractive

echo "==> packages"
apt-get update
apt-get install -y --no-install-recommends \
    ca-certificates curl gnupg git jq rclone fail2ban cron \
    unattended-upgrades chrony lsb-release apt-transport-https

echo "==> timezone + clock"
timedatectl set-timezone Asia/Kolkata
timedatectl set-ntp true
usermod -aG systemd-timesync "$DEPLOY_USER" 2>/dev/null || true

echo "==> swap (4 GB; Next.js builds and the daily job spike above 8 GB RAM)"
if ! swapon --show | grep -q '/swapfile'; then
    if ! fallocate -l 4G /swapfile 2>/dev/null; then
        dd if=/dev/zero of=/swapfile bs=1M count=4096 status=none
    fi
    chmod 600 /swapfile
    mkswap /swapfile >/dev/null
    swapon /swapfile
fi
if ! grep -q '^/swapfile ' /etc/fstab; then
    echo '/swapfile none swap sw 0 0' >>/etc/fstab
fi

echo "==> kernel tuning"
cat >/etc/sysctl.d/99-cropfresh.conf <<'EOF'
vm.swappiness = 10
vm.overcommit_memory = 1
net.core.somaxconn = 1024
EOF
sysctl --system >/dev/null

echo "==> Docker Engine + compose plugin"
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
cat >/etc/apt/sources.list.d/docker.list <<EOF
deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable
EOF
apt-get update
apt-get install -y --no-install-recommends \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

mkdir -p /etc/docker
if [ ! -f /etc/docker/daemon.json ]; then
    cat >/etc/docker/daemon.json <<'EOF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "20m", "max-file": "3" }
}
EOF
fi
systemctl enable --now docker
usermod -aG docker "$DEPLOY_USER"

echo "==> PostgreSQL 18 client (backup.sh + psql on the host)"
install -d /usr/share/postgresql-common/pgdg
curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc
cat >/etc/apt/sources.list.d/pgdg.list <<EOF
deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt $(. /etc/os-release && echo "$VERSION_CODENAME")-pgdg main
EOF
apt-get update
apt-get install -y --no-install-recommends postgresql-client-18

echo "==> fail2ban for SSH"
cat >/etc/fail2ban/jail.d/sshd.local <<'EOF'
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
EOF
systemctl enable --now fail2ban
systemctl enable --now cron

echo "==> unattended security updates"
systemctl enable --now unattended-upgrades

echo "==> app directory"
install -d -o "$DEPLOY_USER" -g "$DEPLOY_USER" /opt/cropfresh

cat <<EOF

Bootstrap done.

Next:
  1. Log out and back in (or run: newgrp docker) so $DEPLOY_USER can use Docker.
  2. If you have not cloned yet: clone the repo into /opt/cropfresh as $DEPLOY_USER (deploy key, not a PAT in the URL).
  3. Create /opt/cropfresh/.env from deploy/nirvana/.env.cloud.example, chmod 600.
  4. Point DNS at the VM, then start the stack (see the guide).

EOF
