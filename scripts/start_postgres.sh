#!/usr/bin/env bash
# Start the CropFresh dev PostgreSQL cluster (permanent data directory on SSD).
# Safe to run at any time; no-ops if the cluster is already running.
#
#   scripts/start_postgres.sh
#
# The cluster runs on port 5433 so it never collides with a system Postgres on
# 5432. Connection string: postgres://cropfresh@127.0.0.1:5433/market_intel
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGDATA="$PROJECT_DIR/pgdata"
LOGDIR="$PROJECT_DIR/logs"
PG_BIN="$(command -v pg_ctl || true)"
PORT=5433

mkdir -p "$LOGDIR"

if [ -z "$PG_BIN" ]; then
  for d in /usr/lib/postgresql/*/bin; do
    if [ -x "$d/pg_ctl" ]; then
      PG_BIN="$d/pg_ctl"
      break
    fi
  done
fi
[ -n "$PG_BIN" ] || { echo "pg_ctl not found; install postgresql client/server 16+" >&2; exit 1; }

if "$PG_BIN" -D "$PGDATA" status >/dev/null 2>&1; then
  echo "Postgres already running from $PGDATA (port $PORT)"
  exit 0
fi

"$PG_BIN" -D "$PGDATA" -l "$LOGDIR/postgres.log" \
  -o "-p $PORT -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp" \
  -w start

echo "Postgres ready: postgres://cropfresh@127.0.0.1:5433/market_intel"
