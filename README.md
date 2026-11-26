# CropFresh — Market Intelligence (Future Price Intelligence)

Honest price forecasting for Indian mandi markets: daily ingestion from
data.gov.in, walk-forward backtested models, and a Next.js dashboard. A
forecast is served as VALIDATED only when it has a held-out backtest that
beats the naive baseline inside the accuracy gate; otherwise it is labelled
NOT_RECOMMENDED or UNTESTED.

> Forecasts are estimates based on historical mandi prices and may be
> inaccurate. Do not use them as the sole basis for buying, selling, or
> storage decisions.

## Architecture

```
data.gov.in feed ──► daily_collect (catch-up ingest, idempotent)
                        │
                        ▼
        PostgreSQL 16 + TimescaleDB  ◄── market_intel.mandi_prices (~28M rows)
          │            │                       + price_forecasts, model_selection,
          │            │                        model_registry, forecast_actuals,
          │            │                        forecast_evaluations, job_alerts
          ▼            ▼
   FastAPI (api)   scheduler (06:30 IST, in-container)
     │  /api/v1/prices/* /forecasts /accuracy/summary
     │  /admin/* (X-Admin-Token), /admin/health (public aggregates)
     ▼
   Next.js dashboard (localhost:3100 / FPI_DASHBOARD_ORIGIN)
```

- **Forecast service** — `services/forecast/` (Python 3.12, FastAPI)
- **Dashboard** — `services/dashboard/` (Next.js 15, App Router)
- **DB** — PostgreSQL 16 + TimescaleDB, init SQL in `db/init/`
- **Containers** — `docker-compose.yml`, run with Podman:
  `podman compose -f docker-compose.yml up -d`

## Run locally

```bash
cp .env.example .env          # then fill real values
podman compose -f docker-compose.yml up -d
curl http://localhost:8000/health
```

API docs: http://localhost:8000/docs · Dashboard: http://localhost:3100

**Database:** everything (API, scheduler, tests, scripts) uses the permanent database
`postgres://cropfresh@127.0.0.1:5433/market_intel` — the compose db on the durable `pgdata/`
cluster. The old temporary `/tmp` Postgres cluster was removed 2026-11-26; never read from it.

## Run tests

```bash
cd services/forecast
.venv/bin/python -m unittest discover -s tests -t .
```

## Run the daily import (manual catch-up)

```bash
bash scripts/daily_collect.sh
```

## Rebuild the Phase 1 data foundation (masters, data quality, aggregates)

```bash
cd services/forecast
DATABASE_URL="postgres://cropfresh:<POSTGRES_PASSWORD from .env>@localhost:5433/market_intel" \
  .venv/bin/python scripts/phase1_build.py --all
```

Steps: `--masters` (state/district/commodity/mandi masters + aliases),
`--dq` (per commodity-mandi data-quality rows and scores), `--aggregates`
(daily per-mandi price aggregates), `--report` (coverage report). All steps
are additive and idempotent; raw `mandi_prices` rows are never modified. See
`docs/forecasting/PHASE_1_DATA_FOUNDATION.md`.

Fetches `MAX(arrival_date)+1 → today`, re-fetches the last 3 days, upserts
into `market_intel.mandi_prices`, logs to `market_intel.daily_import_log`.
Idempotent — safe to rerun.

## Run forecasts

```bash
cd services/forecast
.venv/bin/python -m app.forecasting.run          # generate + store forecasts
.venv/bin/python scripts/backtest.py --top 500   # honest backtest + registry
.venv/bin/python scripts/evaluate_live.py        # forecast-vs-actual monitoring
.venv/bin/python scripts/data_quality.py         # data-quality checks + alerts
```

## Deploy

See `docs/forecast/deployment_runbook.md` (start, health, manual runs,
restore, rollback). All compose services run `restart: unless-stopped` with
health checks; the scheduler runs inside compose, not laptop cron.

## Database schema

- `market_intel.mandi_prices` — historical daily prices (main table)
- `public.mandi_prices` — older 8.2M-row table, kept until decommissioned
- `public.price_forecasts` — served forecasts with `evaluation_status`
  (VALIDATED / NOT_RECOMMENDED / UNTESTED), `model_version`,
  `data_cutoff_date`, `aggregation_method`
- `public.validated_price_forecasts` — view: gate-passing rows only
- `public.model_selection` — per-pair validation/holdout/naive MAPE
- `public.model_registry` — model versions, periods, statuses
- `market_intel.forecast_actuals` — live forecast-vs-actual evaluations
- `market_intel.pipeline_alerts`, `public.job_alerts` — operational alerts
- `public.daily_import_log` — ingestion run history

Full column detail: `db/init/*.sql`; forecast docs: `docs/forecast/`.

## API endpoints (selection)

- `GET /api/v1/commodities`, `/prices/current`, `/prices/history`
- `GET /api/v1/forecasts?commodity=&mandi=&days=` — includes
  `evaluation_status` per horizon and the accuracy disclaimer
- `GET /api/v1/accuracy/summary` — live MAPE, counts, data freshness
- `GET /api/v1/geo/cascade`, `/crop-view` (FPI-002)
- `GET /admin/health` (public aggregates), `/admin/*` mutations (token)

## Backup and restore

```bash
bash services/forecast/scripts/backup.sh    # verified gzip dump + retention
DATABASE_URL=... bash services/forecast/scripts/restore.sh backups/fpi-db-<stamp>.sql.gz
```

Keeps 7 daily, 4 weekly, 3 monthly; every dump is integrity- and size-checked.

## Known limitations

See `docs/forecast/known_limitations.md` — notably the unfillable
Apr–Nov 2026 source gap, UNTESTED pairs on short history, and that live
monitoring needs 2–4 weeks before "production-ready" claims.
