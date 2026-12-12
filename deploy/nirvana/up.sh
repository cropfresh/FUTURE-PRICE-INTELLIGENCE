#!/usr/bin/env bash
# CropFresh FPI — bring the production stack up on the VM and prove it.
#
# From /opt/cropfresh:
#   bash deploy/nirvana/up.sh
#
# Expects .env next to the repo root (written by pg18-abs.sh, completed by you
# with ADMIN_API_TOKEN, domains and the data.gov.in key).
set -euo pipefail
cd "$(dirname "$0")/../.."

COMPOSE=(docker compose --env-file .env -f deploy/nirvana/docker-compose.prod.yml)
log() { echo "==> $*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ -f .env ] || die ".env missing at repo root"
# Load .env into the environment: psql needs DATABASE_URL (password included)
# and compose needs the same values. pg18-abs.sh writes plain KEY=VALUE lines,
# so sourcing is safe; grepping single keys left the rest unset.
set -a
# shellcheck disable=SC1091
. ./.env
set +a

: "${DATABASE_URL:?DATABASE_URL is empty in .env}"
[ -n "${ADMIN_API_TOKEN:-}" ] || die "ADMIN_API_TOKEN is empty in .env (required: /admin/* fails closed)"
[ -n "${FPI_DOMAIN:-}" ]      || die "FPI_DOMAIN is empty in .env"
[ -n "${API_DOMAIN:-}" ]      || die "API_DOMAIN is empty in .env"

log "host postgres"
pg_isready -h 127.0.0.1 -p 5432 -q || die "PostgreSQL is not running on 127.0.0.1:5432"
# Use DATABASE_URL from .env: a bare -U/-d psql call prompts for a password, which
# hangs an unattended run.
psql "$DATABASE_URL" -Atc 'select 1 from market_intel.mandi_prices limit 1' >/dev/null \
  || die "cannot read market_intel.mandi_prices via DATABASE_URL"

log "building and starting"
"${COMPOSE[@]}" up -d --build

# 120 s ceiling: 24 x 5 s. Only services that define a healthcheck appear with a
# state; scheduler and caddy have none, so an empty Health is not a failure.
log "waiting for health (120 s)"
for i in $(seq 1 24); do
  unhealthy="$("${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' |
    grep -E ' (starting|unhealthy)$' || true)"
  [ -z "$unhealthy" ] && break
  sleep 5
done
"${COMPOSE[@]}" ps
[ -z "$unhealthy" ] || die "still unhealthy after 120 s: $unhealthy"

log "service checks"
fail=0
for path in /admin/health /api/v1/commodities /api/v1/accuracy/summary; do
  # /admin/health aggregates ~28M rows: 36s measured 2026-12-12, so 15s was a
  # guaranteed false failure.
  code="$(curl -s -o /dev/null -w '%{http_code} %{time_total}' -m 120 "http://127.0.0.1:8000$path" 2>/dev/null || echo "000 0")"
  echo "  api $path -> $code"
  case "$code" in 200*) : ;; *) fail=1 ;; esac
done
code="$(curl -s -o /dev/null -w '%{http_code} %{time_total}' -m 15 http://127.0.0.1:3000/ || echo "000 0")"
echo "  dashboard / -> $code"
case "$code" in 200*) : ;; *) fail=1 ;; esac

[ "$fail" -eq 0 ] || die "one or more endpoints are not 200; see: ${COMPOSE[*]} logs --tail=100"
log "stack healthy at https://${FPI_DOMAIN} and https://${API_DOMAIN}"
