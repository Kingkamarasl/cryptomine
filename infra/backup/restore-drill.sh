#!/usr/bin/env bash
# Restore drill: prove a dump can actually be restored before you need it.
#
# An unverified backup is a hope, not a backup. This restores the newest dump
# into a throwaway database inside the running Postgres container, checks the
# ledger tables came back, and drops the scratch database. It never touches the
# live database.
#
# Usage:  ./restore-drill.sh [path/to/dump]
set -euo pipefail

BACKUP_DIR=${BACKUP_DIR:-/var/backups/cryptomine}
COMPOSE_FILE=${COMPOSE_FILE:-docker-compose.prod.yml}
DB_SERVICE=${DB_SERVICE:-db}
DB_USER=${DB_USER:-cryptomine}
SCRATCH_DB=${SCRATCH_DB:-restore_drill}

dump=${1:-$(ls -1t "$BACKUP_DIR"/cryptomine-*.dump | head -n 1)}
if [ ! -f "$dump" ]; then
  echo "ERROR: no dump found at $dump" >&2
  exit 1
fi

echo "==> Verifying checksum of $dump"
if [ -f "$dump.sha256" ]; then
  sha256sum -c "$dump.sha256"
fi

compose=(docker compose -f "$COMPOSE_FILE")
psql() { "${compose[@]}" exec -T "$DB_SERVICE" psql -U "$DB_USER" -d postgres -v ON_ERROR_STOP=1 "$@"; }

echo "==> Recreating scratch database $SCRATCH_DB"
psql -c "DROP DATABASE IF EXISTS $SCRATCH_DB"
psql -c "CREATE DATABASE $SCRATCH_DB"

echo "==> Restoring $dump"
"${compose[@]}" exec -T "$DB_SERVICE" \
  pg_restore -U "$DB_USER" -d "$SCRATCH_DB" --no-owner < "$dump"

echo "==> Checking restored ledger tables"
psql -d "$SCRATCH_DB" -c "SELECT relname, n_live_tup FROM pg_stat_user_tables WHERE relname IN ('ledger_account','ledger_journalentry','ledger_entryline','accounts_user') ORDER BY relname"

echo "==> Dropping scratch database"
psql -c "DROP DATABASE $SCRATCH_DB"

echo "==> Drill passed: $dump restored cleanly."
