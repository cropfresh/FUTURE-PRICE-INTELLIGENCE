#!/bin/bash
# Daily FPI job: ingest latest arrivals, refresh forecasts, log recommendations.
# Intended to be scheduled via cron (see ticket FPI-001, phase 4); when run in
# the container (see services/forecast/scripts/entry.sh) cron calls this file.
# Failures are recorded in job_alerts and visible at GET /admin/health.
set -euo pipefail
cd "$(dirname "$0")/.."

export DATABASE_URL="${DATABASE_URL:-postgresql://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel}"
# Log next to the project by default — /tmp is wiped on reboot (FPI-003).
LOG_DIR="${FPI_LOG_DIR:-$PWD/logs}"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/fpi_daily.log"

VENV="$PWD/.venv"
# In containers the system interpreter already has the deps; set FPI_PYTHON
# to skip venv creation (see services/forecast/Dockerfile).
if [ -n "${FPI_PYTHON:-}" ]; then
  PYTHON_BIN="$FPI_PYTHON"
elif [ -x "$VENV/bin/python" ]; then
  PYTHON_BIN="$VENV/bin/python"
else
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q -r requirements.txt
  PYTHON_BIN="$VENV/bin/python"
fi

# On any failed step, store an alert (best effort) and exit non-zero so the
# scheduler's own alerting (cron mail, container restart, ops) also fires.
fail() {
  local rc=$?
  "$PYTHON_BIN" scripts/alert.py "run_daily.sh failed: step '${LAST_STEP:-unknown}' exit $rc" \
    --job daily_job --severity error || echo "alert write failed" >&2
  exit "$rc"
}
trap 'fail' ERR
step() { LAST_STEP=$1; "$@"; }

{
  echo "=== $(date -Is) starting daily run ==="
  if [ "${FPI_SKIP_PODMAN:-0}" != "1" ] && command -v podman >/dev/null 2>&1; then
    podman compose -f ../../docker-compose.yml up -d db redis
  fi
  # catch up the feed from offset 0; upsert is idempotent, checkpoint not needed
  FPI_FORCE_LOCAL_PG=0 FPI_CHECKPOINT="$LOG_DIR/fpi_backfill_offset.txt" \
    step "$PYTHON_BIN" scripts/backfill.py
  step "$PYTHON_BIN" scripts/daily_job.py "$@"
  # archive forecast rows past the keep-window (soft-delete; no-op when fresh)
  step "$PYTHON_BIN" scripts/retention.py
  # coverage check: gap/stale/mandi-spelling problems land in job_alerts
  step "$PYTHON_BIN" scripts/data_health.py || true
  echo "=== $(date -Is) done ==="
} >>"$LOG" 2>&1
