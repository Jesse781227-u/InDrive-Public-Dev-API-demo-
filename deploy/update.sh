#!/usr/bin/env bash
# Run every minute by cron: deploy the branch when GitHub has a new commit.
set -euo pipefail

BRANCH=${BRANCH:-main}
cd /opt/rideops

# One deploy at a time; a build can take longer than a minute.
exec 9>/tmp/rideops-deploy.lock
flock -n 9 || exit 0

git fetch --quiet origin "$BRANCH"
if [ "$(git rev-parse HEAD)" = "$(git rev-parse "origin/$BRANCH")" ]; then
  exit 0
fi

echo "$(date -u +%FT%TZ) deploying $(git rev-parse --short "origin/$BRANCH")"
git reset --hard "origin/$BRANCH"
cd deploy
docker compose up -d --build --remove-orphans
docker image prune -f >/dev/null
