#!/bin/bash
# Database backup: pg_dump → gzip → backups/, keep the newest $FPI_BACKUP_KEEP.
# Schedule on the host (or run manually):
#   30 7 * * *  bash <repo>/services/forecast/scripts/backup.sh
# Restore (use the version matching the dump):
#   gunzip -c <file>.sql.gz | psql "$DATABASE_URL"
set -euo pipefail
cd "$(dirname "$0")"

DATABASE_URL="${DATABASE_URL:-postgresql://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel}"
KEEP="${FPI_BACKUP_KEEP:-14}"
OUT_DIR="${FPI_BACKUP_DIR:-$PWD/backups}"
mkdir -p "$OUT_DIR"

STAMP=$(date +%Y%m%d-%H%M%S)
FILE="$OUT_DIR/fpi-db-$STAMP.sql.gz"
pg_dump "$DATABASE_URL" --no-password | gzip > "$FILE"
echo "wrote $FILE ($(du -h "$FILE" | cut -f1))"
ls -1t "$OUT_DIR"/fpi-db-*.sql.gz | tail -n +"$((KEEP + 1))" | xargs -r rm --
