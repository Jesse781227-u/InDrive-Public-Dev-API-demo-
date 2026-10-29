#!/usr/bin/env bash
# One-time setup of a fresh Ubuntu server (Oracle Cloud Always Free, or any
# other). Run as the default user, which has sudo:
#
#   curl -fsSL <raw URL of this file> -o server-setup.sh   (or paste it)
#   bash server-setup.sh git@github.com:OWNER/REPO.git
#
# The first run creates a read-only deploy key and prints it: add it to the
# repository (Settings > Deploy keys), then run the script again. The second
# run clones the repository, creates deploy/.env with fresh secrets, starts
# everything, and from then on the server deploys main by itself within a
# minute of each push (deploy/update.sh). Running it again is harmless.
set -euo pipefail

REPO=${1:?usage: bash server-setup.sh git@github.com:OWNER/REPO.git}
BRANCH=${BRANCH:-main}
APP_DIR=/opt/rideops

# Docker, from Docker's own repository.
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER"
sudo systemctl enable --now docker

# Swap, so a build on a 1 GB machine does not run out of memory.
if ! sudo swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

# Oracle's Ubuntu images reject everything but SSH in iptables, in addition
# to the cloud firewall (the subnet's security list). Allow HTTP and HTTPS.
if command -v iptables >/dev/null; then
  for port in 80 443; do
    for proto in tcp udp; do
      if ! sudo iptables -C INPUT -p "$proto" --dport "$port" -j ACCEPT 2>/dev/null; then
        sudo iptables -I INPUT 5 -p "$proto" --dport "$port" -j ACCEPT
      fi
    done
  done
  if command -v netfilter-persistent >/dev/null; then
    sudo netfilter-persistent save
  fi
fi

# A read-only deploy key for the repository.
KEY="$HOME/.ssh/github_deploy"
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N "" -C "rideops-server" -f "$KEY" -q
fi
if ! grep -q "github_deploy" "$HOME/.ssh/config" 2>/dev/null; then
  printf 'Host github.com\n  IdentityFile %s\n  IdentitiesOnly yes\n' "$KEY" >>"$HOME/.ssh/config"
  chmod 600 "$HOME/.ssh/config"
fi
ssh-keyscan -t ed25519 github.com 2>/dev/null >>"$HOME/.ssh/known_hosts"
sort -u -o "$HOME/.ssh/known_hosts" "$HOME/.ssh/known_hosts"

if ! git ls-remote "$REPO" >/dev/null 2>&1; then
  echo
  echo "Add this key to the repository: Settings > Deploy keys > Add deploy key"
  echo "(leave 'Allow write access' unticked), then run this script again."
  echo
  cat "$KEY.pub"
  exit 1
fi

sudo mkdir -p "$APP_DIR"
sudo chown "$USER:$USER" "$APP_DIR"
if [ ! -d "$APP_DIR/.git" ]; then
  git clone --branch "$BRANCH" "$REPO" "$APP_DIR"
fi
mkdir -p "$APP_DIR/deploy/backups"

# Secrets: generated once, never overwritten. Keep a copy somewhere safe:
# changing the pepper invalidates every API key, and changing an encryption
# key makes the data it protected unreadable.
ENV_FILE="$APP_DIR/deploy/.env"
if [ ! -f "$ENV_FILE" ]; then
  key() { python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"; }
  hex() { python3 -c "import secrets;print(secrets.token_hex(32))"; }
  public_ip=$(curl -fsS https://api.ipify.org)
  (
    umask 077
    cat >"$ENV_FILE" <<EOF
SITE_ADDRESS=${public_ip//./-}.sslip.io
POSTGRES_PASSWORD=$(hex)
APP_ENVIRONMENT=test
CREDENTIAL_PEPPER=$(hex)
METRICS_TOKEN=$(hex)
GUEST_TOKEN_ENCRYPTION_KEY=$(key)
WEBHOOK_SECRET_ENCRYPTION_KEY=$(key)
SANDBOX_KEYS_ENABLED=true
SANDBOX_KEYS_PER_HOUR=5
CONSOLE_ACCESS_TOKEN=
EOF
  )
  echo "Created $ENV_FILE"
fi

# Deploy main within a minute of each push, and back up the database nightly.
(
  crontab -l 2>/dev/null | grep -v "$APP_DIR/deploy/" || true
  echo "* * * * * BRANCH=$BRANCH bash $APP_DIR/deploy/update.sh >>$APP_DIR/deploy/backups/deploy.log 2>&1"
  echo "30 2 * * * bash $APP_DIR/deploy/backup.sh >>$APP_DIR/deploy/backups/backup.log 2>&1"
) | crontab -

# First start. sg runs it with the docker group this script just granted.
sg docker -c "cd $APP_DIR/deploy && docker compose up -d --build"
echo
echo "Running at https://$(grep ^SITE_ADDRESS= "$ENV_FILE" | cut -d= -f2)"
