#!/usr/bin/env bash
# Nightly PostgreSQL + media backup for the production compose stack.
#
# The database is the ledger: losing it loses customer balances. This script
# takes a consistent custom-format dump, checksums it, prunes old copies, and
# refuses to leave a silently-empty file behind.
#
# Media (KYC documents) is backed up separately because it lives on a volume:
# a database dump alone cannot restore an identity document.
#
# Usage:  ./backup.sh
# Env:    BACKUP_DIR, RETENTION_DAYS, COMPOSE_FILE, DB_SERVICE, DB_NAME, DB_USER,
#         MEDIA_VOLUME (docker volume name; set empty to skip the media archive)
set -euo pipefail

BACKUP_DIR=${BACKUP_DIR:-/var/backups/cryptomine}
RETENTION_DAYS=${RETENTION_DAYS:-14}
COMPOSE_FILE=${COMPOSE_FILE:-docker-compose.prod.yml}
DB_SERVICE=${DB_SERVICE:-db}
DB_NAME=${DB_NAME:-cryptomine}
DB_USER=${DB_USER:-cryptomine}
MEDIA_VOLUME=${MEDIA_VOLUME-cryptomine_media-data}

mkdir -p "$BACKUP_DIR"
stamp=$(date -u +%Y%m%dT%H%M%SZ)

dump="$BACKUP_DIR/cryptomine-$stamp.dump"
tmp="$dump.tmp"
trap 'rm -f "$tmp"' EXIT

echo "==> Dumping $DB_NAME from $DB_SERVICE"
docker compose -f "$COMPOSE_FILE" exec -T "$DB_SERVICE" \
  pg_dump -U "$DB_USER" -d "$DB_NAME" --format=custom --no-owner > "$tmp"

# A dump that is empty (or a few bytes of header) means the pipeline failed
# somewhere silent. Never rotate a good backup out for a bad one.
size=$(wc -c < "$tmp")
if [ "$size" -lt 1024 ]; then
  echo "ERROR: dump is only $size bytes; refusing to keep it" >&2
  exit 1
fi
mv "$tmp" "$dump"
sha256sum "$dump" > "$dump.sha256"

if [ -n "$MEDIA_VOLUME" ]; then
  media="$BACKUP_DIR/media-$stamp.tar.gz"
  echo "==> Archiving media volume $MEDIA_VOLUME"
  docker run --rm -v "$MEDIA_VOLUME:/media:ro" -v "$BACKUP_DIR:/backup" alpine:3 \
    tar -czf "/backup/$(basename "$media")" -C /media .
  sha256sum "$media" > "$media.sha256"
fi

echo "==> Pruning backups older than $RETENTION_DAYS days"
find "$BACKUP_DIR" -maxdepth 1 \( -name 'cryptomine-*.dump*' -o -name 'media-*.tar.gz*' \) \
  -mtime "+$RETENTION_DAYS" -delete

echo "==> Done. Latest: $dump"
echo "IMPORTANT: copy $BACKUP_DIR off this host. A backup on the same disk"
echo "as the database is not a backup. Run ./restore-drill.sh periodically."
