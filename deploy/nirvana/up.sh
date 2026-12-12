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
grep -q '^ADMIN_API_TOKEN=.\+' .env || die "ADMIN_API_TOKEN is empty in .env (required: /admin/* fails closed)"
grep -q '^FPI_DOMAIN=.\+' .env    || die "FPI_DOMAIN is empty in .env"
grep -q '^API_DOMAIN=.\+' .env    || die "API_DOMAIN is empty in .env"

log "host postgres"
pg_isready -h 127.0.0.1 -p 5432 -q || die "PostgreSQL is not running on 127.0.0.1:5432"
psql -h 127.0.0.1 -p 5432 -U "$(grep -oP '^POSTGRES_USER=\K.*' .env)" -d "$(grep -oP '^POSTGRES_DB=\K.*' .env)" \
  -Atc 'select count(*) from market_intel.mandi_prices' >/dev/null || die "cannot read market_intel.mandi_prices"

log "building and starting"
"${COMPOSE[@]}" up -d --build

log "waiting for health"
for i in $(seq 1 60); do
  unhealthy="$("${COMPOSE[@]}" ps --format '{{.Service}} {{.Health}}' | grep -v 'healthy' | grep -v '^$' || true)"
  [ -z "$unhealthy" ] && break
  sleep 5
done
"${COMPOSE[@]}" ps

log "service checks"
fail=0
for path in /admin/health /api/v1/commodities /api/v1/accuracy/summary; do
  code="$(curl -s -o /dev/null -w '%{http_code} %{time_total}' -m 15 "http://127.0.0.1:8000$path" 2>/dev/null || echo "000 0")"
  echo "  api $path -> $code"
  case "$code" in 200*) : ;; *) fail=1 ;; esac
done
code="$(curl -s -o /dev/null -w '%{http_code} %{time_total}' -m 15 http://127.0.0.1:3000/ || echo "000 0")"
echo "  dashboard / -> $code"
case "$code" in 200*) : ;; *) fail=1 ;; esac

[ "$fail" -eq 0 ] || die "one or more endpoints are not 200; see: ${COMPOSE[*]} logs --tail=100"
log "stack healthy at https://$(grep -oP '^FPI_DOMAIN=\K.*' .env) and https://$(grep -oP '^API_DOMAIN=\K.*' .env)"
