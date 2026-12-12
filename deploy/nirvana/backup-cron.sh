#!/usr/bin/env bash
# CropFresh FPI — nightly backup for the Nirvana single-VM deploy.
#
# Cron (host timezone is Asia/Kolkata after bootstrap.sh):
#   0 2 * * * /opt/cropfresh/deploy/nirvana/backup-cron.sh >> /home/ubuntu/fpi-backup.log 2>&1
#
# Reuses services/forecast/scripts/backup.sh (verified dump), then enforces
# 7 daily / 4 weekly / 3 monthly retention with prune-backups.sh. The DB port
# is bound to 127.0.0.1 only; pg_dump runs on the host with the PostgreSQL 18
# client installed by bootstrap.sh.
#
# Optional offsite copy: set FPI_OFFSITE_REMOTE in .env, e.g.
#   nirvana:cropfresh-backups/db
# and configure rclone with the Nirvana S3 endpoint (see the deployment guide).
# rclone sync mirrors the retained set, so the bucket does not grow forever.
set -euo pipefail

APP_DIR="${FPI_APP_DIR:-/opt/cropfresh}"
cd "$APP_DIR"

# Use the PostgreSQL 18 client on hosts where the default pg_dump is newer.
# The cloud VM installs PG18 as the default; local cron sets PG_BIN.
export PATH="${PG_BIN:-/usr/lib/postgresql/18/bin}:$PATH"

# shellcheck disable=SC1091
if [ -f ./.env ]; then
    set -a
    . ./.env
    set +a
fi

# Port comes from DATABASE_URL (written by pg18-abs.sh). The cloud VM runs
# PostgreSQL 18 on the host at 127.0.0.1:5432; a dev laptop may use another
# port. Never hardcode either.
: "${DATABASE_URL:?DATABASE_URL is not set - source /opt/cropfresh/.env}"
db_authority="${DATABASE_URL#*://}"
db_authority="${db_authority%%/*}"
db_hostport="${db_authority##*@}"
DB_HOST="${db_hostport%:*}"
DB_PORT="${db_hostport##*:}"
[ "$DB_HOST" != "$db_hostport" ] || DB_HOST=127.0.0.1
case "$DB_PORT" in '' | *[!0-9]*) DB_PORT=5432 ;; esac
DB_NAME="${POSTGRES_DB:-market_intel}"
export FPI_BACKUP_DIR="${FPI_BACKUP_DIR:-$APP_DIR/backups}"

pg_isready -q -h "$DB_HOST" -p "$DB_PORT" -d "$DB_NAME" || {
    echo "database is not reachable on ${DB_HOST}:${DB_PORT}" >&2
    exit 1
}

mkdir -p "$FPI_BACKUP_DIR"
bash services/forecast/scripts/backup.sh

# backup.sh's own prune only removes dumps older than 3 months; enforce the
# documented 7-daily / 4-weekly / 3-monthly retention for the cloud VM.
bash deploy/nirvana/prune-backups.sh "$FPI_BACKUP_DIR"

if [ -n "${FPI_OFFSITE_REMOTE:-}" ]; then
    if ! command -v rclone >/dev/null 2>&1; then
        echo "FPI_OFFSITE_REMOTE is set but rclone is not installed" >&2
        exit 1
    fi
    # Sync rather than copy so the offsite copy follows local retention.
    # Guard against wiping the remote if the local directory is empty/lost.
    if compgen -G "$FPI_BACKUP_DIR/fpi-db-*.sql.gz" >/dev/null; then
        rclone sync "$FPI_BACKUP_DIR" "$FPI_OFFSITE_REMOTE" \
            --include 'fpi-db-*.sql.gz' \
            --transfers 2 --checkers 4
        echo "offsite sync done: $FPI_OFFSITE_REMOTE"
    else
        echo "offsite sync skipped: no local fpi-db-*.sql.gz files" >&2
    fi
fi
