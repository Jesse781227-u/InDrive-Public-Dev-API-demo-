#!/usr/bin/env bash
# Run nightly by cron: dump the database, keeping the last 14 dumps.
set -euo pipefail
cd /opt/rideops/deploy
docker compose exec -T postgres pg_dump -U rideops rideops | gzip >"backups/rideops-$(date +%F).sql.gz"
ls -1t backups/rideops-*.sql.gz | tail -n +15 | xargs -r rm --
