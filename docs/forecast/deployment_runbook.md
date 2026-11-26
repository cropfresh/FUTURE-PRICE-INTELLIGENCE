# Deployment runbook

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** docker-compose.yml (6 services, all `restart: unless-stopped`, healthchecks); `services/forecast/scripts/backup.sh` verified 2026-11-25 (918 MB dump, gunzip -t passed).

## Prerequisites

- Podman (or Docker) with compose; 4 GB free RAM for Postgres
- `.env` at the repo root copied from `.env.example` with real values
  (`POSTGRES_PASSWORD`, `DATA_GOV_API_KEY`, `ADMIN_API_TOKEN`,
  `MINIO_ROOT_PASSWORD`, `FPI_DASHBOARD_ORIGIN`)

## Start the stack

```
cd "/home/shrikantha/Projects/Ai Model"
podman compose -f docker-compose.yml up -d        # db, redis, minio, api, dashboard, scheduler
podman compose -f docker-compose.yml ps
```

All services restart automatically (`restart: unless-stopped`) and come back
after a reboot. The scheduler runs the daily job at `FPI_RUN_HOUR_IST`
(06:30 IST default) inside the container — no laptop cron involved.

## Check health

```
curl -s http://localhost:8000/health            # API
curl -s http://localhost:8000/admin/health      # aggregates (public)
curl -s http://localhost:3100 -o /dev/null -w '%{http_code}\n'   # dashboard
podman compose -f docker-compose.yml logs --tail=50 scheduler
```

Health checks (db `pg_isready`, API `/health`, scheduler heartbeat < 26 h,
dashboard HTTP) are declared in docker-compose.yml; `ps` shows their status.

## Manual data update (catch up missed days)

```
bash scripts/daily_collect.sh
```

Fetches from `MAX(arrival_date) + 1 day` through today, re-fetches the last
3 days to catch late/corrected source rows, writes to
`market_intel.mandi_prices`, and logs the run in `market_intel.daily_import_log`.
Safe to run repeatedly (idempotent upsert).

## Run forecasts manually

```
cd services/forecast && .venv/bin/python -m app.forecasting.run   # or scripts/daily_job.py
```

Forecasts are inserted with `evaluation_status` (VALIDATED /
NOT_RECOMMENDED / UNTESTED); the public view `validated_price_forecasts`
exposes only gate-passing rows by default.

## Check logs

Logs live in the `scheduler-logs` volume (mounted at `/app/logs` in the
scheduler, and at `./logs` on the host for host-run jobs) — never /tmp.

```
podman compose -f docker-compose.yml logs --tail=200 api
tail -100 logs/daily_collect.log
```

## Restore a backup

```
export DATABASE_URL="postgres://cropfresh:<password>@127.0.0.1:5433/market_intel"
bash services/forecast/scripts/restore.sh backups/fpi-db-YYYYMMDD-HHMMSS.sql.gz
```

The script verifies gzip integrity, warns, drops and recreates the public
schema, restores, then tells you to run `scripts/sql/gap_report.sql` to
sanity-check coverage. **This replaces the target database** — double-check
the URL before running.

## Rolling back a bad release

1. Stop the affected service: `podman compose ... stop api`
2. Restore the previous image tag (images are tagged per release; rebuild the
   old commit: `git checkout <last-good-commit> && podman compose build api`)
3. If data changed, restore the pre-release backup (see above)
4. Re-run the daily job and confirm `/health` and `/admin/health` are green

## Backups

`services/forecast/scripts/backup.sh` (run by the scheduler daily and/or host
cron) writes verified gzip dumps to `backups/`, keeping 7 daily, 4 weekly and
3 monthly copies. Integrity is verified with `gunzip -t` plus a minimum-size
check on every run.
