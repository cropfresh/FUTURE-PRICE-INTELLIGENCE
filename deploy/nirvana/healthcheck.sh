#!/usr/bin/env bash
# CropFresh FPI — external health check for cron / Healthchecks.io.
#
# Usage:
#   FPI_BASE_URL=https://cropfresh.example.com \
#   FPI_API_BASE_URL=https://api.cropfresh.example.com \
#   HC_URL=https://hc-ping.com/<uuid> \
#   ./deploy/nirvana/healthcheck.sh
#
# Exits non-zero when the dashboard, the API's DB health, or free disk is bad.
# When HC_URL is set, pings Healthchecks.io on success and /fail on failure, so
# a dead VM (no check-in) also alerts.
set -euo pipefail

FPI_BASE_URL="${FPI_BASE_URL:-https://cropfresh.example.com}"
FPI_API_BASE_URL="${FPI_API_BASE_URL:-https://api.cropfresh.example.com}"
HC_URL="${HC_URL:-}"
DISK_MAX_PCT="${DISK_MAX_PCT:-85}"

fail() {
    echo "UNHEALTHY: $*" >&2
    if [ -n "$HC_URL" ]; then
        curl -fsS -m 10 --retry 2 "$HC_URL/fail" >/dev/null 2>&1 || true
    fi
    exit 1
}

curl -fsS --max-time 15 "$FPI_BASE_URL/" -o /dev/null ||
    fail "dashboard $FPI_BASE_URL did not return 2xx"

# Availability first: /readyz is one round trip. /admin/health aggregates ~28M
# rows (36s measured 2026-12-12) and must not gate the uptime check.
curl -fsS --max-time 15 "$FPI_API_BASE_URL/readyz" -o /dev/null ||
    fail "API $FPI_API_BASE_URL/readyz did not return 2xx"

health="$(curl -fsS --max-time 120 "$FPI_API_BASE_URL/admin/health")" ||
    fail "API $FPI_API_BASE_URL/admin/health did not return 2xx"

echo "$health" | jq -e '.status == "ok" and .db.ok == true' >/dev/null ||
    fail "API health is not ok: $(echo "$health" | jq -c '{status, db_ok: .db.ok, error: .db.error}')"

used="$(df --output=pcent / | tail -1 | tr -dc '0-9')"
[ -n "$used" ] || fail "could not read disk usage"
[ "$used" -lt "$DISK_MAX_PCT" ] || fail "disk usage ${used}% >= ${DISK_MAX_PCT}%"

if [ -n "$HC_URL" ]; then
    curl -fsS -m 10 --retry 3 "$HC_URL" >/dev/null
fi
echo "OK: dashboard up, API db ok, disk ${used}%"
