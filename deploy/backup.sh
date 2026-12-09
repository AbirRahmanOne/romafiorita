#!/bin/sh
# Nightly Postgres dump, kept 14 days. Cron (as the deploy user):
#   15 3 * * * /home/ubuntu/romafiorita/deploy/backup.sh >> /home/ubuntu/backups/backup.log 2>&1
# ponytail: local disk only — pairs with Lightsail auto-snapshots; copy off-box (S3/R2) when real orders start.
set -eu
umask 077  # dumps hold customer PII
cd "$(dirname "$0")/.."
dir="$HOME/backups"
mkdir -p "$dir"
docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T postgres \
  pg_dump -U romafiorita -Fc romafiorita > "$dir/romafiorita-$(date +%F).dump"
find "$dir" -name 'romafiorita-*.dump' -mtime +14 -delete
