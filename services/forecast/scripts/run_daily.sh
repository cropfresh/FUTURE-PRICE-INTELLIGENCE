#!/bin/bash
# Daily FPI job: ingest latest arrivals, refresh forecasts, log recommendations.
# Intended to be scheduled via cron (see ticket FPI-001, phase 4).
set -euo pipefail
cd "$(dirname "$0")/.."

export DATABASE_URL="${DATABASE_URL:-postgresql://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel}"

LOG=/tmp/fpi_daily.log
{
  echo "=== $(date -Is) starting daily run ==="
  # durable venv inside the project; recreate after a wipe if missing
  VENV="$PWD/.venv"
  if [ ! -x "$VENV/bin/python" ]; then
    echo "creating venv at $VENV"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q -r requirements.txt
  fi
  # ensure the DB is up (no-op if already running)
  podman compose -f ../../docker-compose.yml up -d db redis
  # catch up the feed from offset 0; upsert is idempotent, checkpoint not needed
  FPI_FORCE_LOCAL_PG=0 FPI_CHECKPOINT=/tmp/fpi_backfill_offset.txt \
    "$VENV/bin/python" scripts/backfill.py
  "$VENV/bin/python" scripts/daily_job.py "$@"
  echo "=== $(date -Is) done ==="
} >>"$LOG" 2>&1
