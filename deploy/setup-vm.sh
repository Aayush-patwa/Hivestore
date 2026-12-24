#!/usr/bin/env bash
# One-time VM bootstrap (Ubuntu/Debian: AWS EC2, Oracle Cloud, Azure, DigitalOcean...):  bash setup-vm.sh
set -euo pipefail
command -v docker >/dev/null || curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER" || true
mkdir -p ~/hivestore && cd ~/hivestore
if [ ! -f .env ]; then
  cat > .env <<ENV
JWT_SECRET=$(openssl rand -hex 32)
CLUSTER_TOKEN=$(openssl rand -hex 32)
MINIO_USER=hivestore
MINIO_PASSWORD=$(openssl rand -hex 16)
# SITE_ADDRESS=hivestore.example.com   # uncomment for automatic HTTPS (DNS must point at this VM)
ENV
  chmod 600 .env
  echo "Generated ~/hivestore/.env with fresh secrets."
fi
echo "Open ports 80 and 443 in your cloud firewall / security group, then push to main."
echo "(log out and back in once so the docker group applies)"
