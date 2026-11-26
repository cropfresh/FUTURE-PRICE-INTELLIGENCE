#!/bin/bash
# Restore a backup produced by backup.sh into the database at $DATABASE_URL.
#
# Usage: bash services/forecast/scripts/restore.sh backups/fpi-db-YYYYMMDD-HHMMSS.sql.gz
#
# WARNING: this REPLACES the contents of the target database. The script
# drops and recreates the public schema of $DATABASE_URL. Verify the target
# before running. Never point it at a database you have not backed up.
set -euo pipefail

FILE="${1:?usage: restore.sh <backups/fpi-db-STAMP.sql.gz>}"
DATABASE_URL="${DATABASE_URL:?set DATABASE_URL to the target database}"

if ! gunzip -t "$FILE"; then
    echo "backup file failed integrity check: $FILE" >&2
    exit 1
fi

echo "Restoring $FILE into $DATABASE_URL"
echo "This drops the existing public schema. Press Ctrl+C to abort (10s)..."
sleep 10

psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
gunzip -c "$FILE" | psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -q
echo "Restore complete. Run scripts/sql/gap_report.sql to sanity-check coverage."
