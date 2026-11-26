#!/usr/bin/env bash
# Manual daily collect: catch market_intel.mandi_prices up to today.
# Run whenever the laptop is on — it catches up on every missed day itself.
#   ./scripts/daily_collect.sh            (also --dry-run, --from, --to: see the .py)
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGDATA="$PROJECT_DIR/pgdata"
LOG_DIR="$PROJECT_DIR/logs"
PG_BIN="$(command -v pg_ctl || true)"
DB_URL="${DATABASE_URL:-postgres://cropfresh@127.0.0.1:5433/market_intel}"

# ---- 1. Postgres must be reachable on 5433; start it from pgdata if not ----
if ! pg_isready -q -h 127.0.0.1 -p 5433 2>/dev/null; then
  echo "Postgres not reachable on 127.0.0.1:5433 — starting the pgdata cluster..."
  if [ -z "$PG_BIN" ]; then
    for d in /usr/lib/postgresql/*/bin; do
      if [ -x "$d/pg_ctl" ]; then PG_BIN="$d/pg_ctl"; break; fi
    done
  fi
  [ -n "$PG_BIN" ] || { echo "pg_ctl not found; install postgresql 16+" >&2; exit 1; }
  mkdir -p "$LOG_DIR"
  "$PG_BIN" -D "$PGDATA" -l "$LOG_DIR/postgres.log" start
  for _ in $(seq 1 30); do
    pg_isready -q -h 127.0.0.1 -p 5433 && break
    sleep 1
  done
fi
pg_isready -q -h 127.0.0.1 -p 5433 || { echo "Postgres still not reachable on 5433" >&2; exit 1; }

# ---- 2. The data directory must be the permanent SSD one, never tmpfs ----
if df --output=fstype "$PGDATA" 2>/dev/null | tail -1 | grep -qi tmpfs; then
  echo "ABORT: $PGDATA is on tmpfs — data would not survive a reboot" >&2
  exit 1
fi

# ---- 3. Collect ----
PY="$PROJECT_DIR/services/forecast/.venv/bin/python"
if [ ! -x "$PY" ]; then PY="$(command -v python3)"; fi
cd "$PROJECT_DIR/services/forecast"
exec "$PY" "$PROJECT_DIR/scripts/daily_collect.py" "$@"
