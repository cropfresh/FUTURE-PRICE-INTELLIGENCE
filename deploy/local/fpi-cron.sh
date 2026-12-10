#!/usr/bin/env bash
# Dev-host cron entry point for the FPI pipeline.
#
# The Nirvana VM is not provisioned yet, so this schedules the same scripts on
# the development machine. On the cloud VM use the entries in
# docs/forecast/cloud-deployment-nirvana.md §8–§9 instead (the DB there is a
# container, not the repo's pgdata/ cluster).
#
# Run the daily job at 22:00 IST, not 06:30: data.gov.in replaces its snapshot
# at ~08:30 IST each morning and the feed only holds the current day. A 22:00
# run captures the finished day; a post-08:30 boot can no longer catch up the
# previous day (2026-12-10: the 09:03 catch-up found only 221 rows for today).
#
# A laptop is not always awake at 22:00/02:00, so `@reboot catchup` fills in a
# daily run or backup that was missed while the machine was off. A lock keeps
# cron and catch-up from overlapping.
#
# Usage: deploy/local/fpi-cron.sh daily|backup|healthcheck|catchup
set -euo pipefail

APP_DIR="${FPI_APP_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$APP_DIR"

PG_CTL="${PG_CTL:-/usr/lib/postgresql/18/bin/pg_ctl}"
PGDATA="${PGDATA:-$APP_DIR/pgdata}"
PG_SOCKET_DIR="${PG_SOCKET_DIR:-/tmp/opencode/pglive}"

mkdir -p "$APP_DIR/logs"
LOCK_FILE="${FPI_LOCK_FILE:-$APP_DIR/logs/fpi-cron.lock}"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "$(date -Is) another fpi-cron run holds $LOCK_FILE; skipping"
    exit 0
fi

ensure_pg() {
    if "$PG_CTL" -D "$PGDATA" status >/dev/null 2>&1; then
        return 0
    fi
    mkdir -p "$PG_SOCKET_DIR" "$APP_DIR/logs"
    echo "$(date -Is) starting PostgreSQL 18 on 127.0.0.1:5433"
    # Close the lock fd in the postmaster: a daemon that inherits it would hold
    # the cron lock forever and every later run would silently "skip"
    # (observed 2026-12-10).
    "$PG_CTL" -D "$PGDATA" -l "$APP_DIR/logs/pg_live.log" \
        -o "-p 5433 -k $PG_SOCKET_DIR -c listen_addresses=127.0.0.1" start 9>&-
}

load_env() {
    if [ -f ./.env ]; then
        set -a
        # shellcheck disable=SC1091
        . ./.env
        set +a
    fi
}

run_daily() {
    ensure_pg
    load_env
    export FPI_SKIP_PODMAN=1
    export FPI_LOG_DIR="$APP_DIR/logs"
    services/forecast/scripts/run_daily.sh
}

run_backup() {
    ensure_pg
    env FPI_APP_DIR="$APP_DIR" \
        PG_BIN="${PG_BIN:-/usr/lib/postgresql/18/bin}" \
        deploy/nirvana/backup-cron.sh
}

run_healthcheck() {
    load_env
    # The cloud env names domains (FPI_DOMAIN/API_DOMAIN); derive URLs.
    : "${FPI_BASE_URL:=${FPI_DOMAIN:+https://$FPI_DOMAIN}}"
    : "${FPI_API_BASE_URL:=${API_DOMAIN:+https://$API_DOMAIN}}"
    if [ -z "${FPI_BASE_URL:-}" ] || [ -z "${FPI_API_BASE_URL:-}" ]; then
        echo "$(date -Is) healthcheck skipped: set FPI_BASE_URL/FPI_API_BASE_URL (or FPI_DOMAIN/API_DOMAIN)"
        return 0
    fi
    export FPI_BASE_URL FPI_API_BASE_URL
    deploy/nirvana/healthcheck.sh
}

daily_done_today() {
    local log="$APP_DIR/logs/fpi_daily.log"
    [ -f "$log" ] || return 1
    # Only an evening run (20:00+) counts as the day's capture. A boot-time
    # catch-up at 09:00 sees a partial feed (the snapshot resets ~08:30); if it
    # marked the day done, a later boot after 22:00 would skip the full day.
    grep -qE "^=== $(date +%F)T(2[0-3]):[0-5][0-9]:.* done ===$" "$log"
}

backup_present_today() {
    compgen -G "$APP_DIR/backups/fpi-db-$(date +%Y%m%d)-*.sql.gz" >/dev/null
}

case "${1:-}" in
    daily)
        run_daily
        ;;
    backup)
        run_backup
        ;;
    healthcheck)
        run_healthcheck
        ;;
    catchup)
        if daily_done_today; then
            echo "$(date -Is) catchup: daily already completed today"
        else
            echo "$(date -Is) catchup: running daily"
            run_daily || echo "$(date -Is) catchup: daily failed"
        fi
        if backup_present_today; then
            echo "$(date -Is) catchup: backup already present today"
        else
            echo "$(date -Is) catchup: running backup"
            run_backup || echo "$(date -Is) catchup: backup failed"
        fi
        ;;
    *)
        echo "usage: $0 daily|backup|healthcheck|catchup" >&2
        exit 2
        ;;
esac
