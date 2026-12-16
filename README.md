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
   FastAPI (api)   scheduler (22:00 IST, in-container)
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

**Database (non-negotiable — AGENTS.md §0):** everything (API, scheduler, tests, backtests, training, scripts) uses the permanent database
`postgres://cropfresh@127.0.0.1:5433/market_intel` — the compose db on the durable `pgdata/`
cluster. The old temporary `/tmp` Postgres cluster was removed 2026-11-26; never read from it.
This database holds the full 2020–2026 archive (2020-01-01 up to today; 31,861,955 `mandi_prices` rows, max `arrival_date` 2026-12-16, checked 2026-12-16) and is the only data source for training: never use any other database, seed, fixture, sample, mock, synthetic, truncated or external source for reads, builds, evaluation or training, and never train on a truncated window (AGENTS.md §0 and §6 rule 7).

Preflight before any data work — confirm the output starts with `market_intel|2020-01-01|`:

```bash
psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -Atc "select current_database(), min(arrival_date), max(arrival_date), count(*) from market_intel.mandi_prices"
# market_intel|2020-01-01|2026-12-16|31861955
```

## Run tests

```bash
cd services/forecast
.venv/bin/python -m unittest discover -s tests -t .
```

The integration tests expect a populated database (Phase 1 masters, aggregates,
`model_selection` and stored forecasts). CI starts from an empty Postgres and
seeds a deterministic fixture before running the suite:

```bash
cd services/forecast
DATABASE_URL=postgres://... python scripts/ci_seed.py
```

`ci_seed.py` is for throwaway/CI databases only: it refuses to run when
`mandi_prices` already has rows unless `--force` is passed, and it only removes
rows it created itself (`source = 'ci-seed-only'`).

## Run the daily import (manual catch-up)

```bash
# Local pgdata/ cluster on 5433: do not start the compose PG16 db.
FPI_SKIP_PODMAN=1 bash services/forecast/scripts/run_daily.sh
```

This runs the same job as the scheduler: backfill/ingest, forecast refresh,
retention, data-health checks, and the accuracy report. It appends to
`services/forecast/logs/fpi_daily.log`; set `FPI_LOG_DIR` to override.

On this dev host the job is also installed in cron through
`deploy/local/fpi-cron.sh` (22:00 forecast, 02:00 backup, 15-minute health
check, plus an `@reboot catchup` that fills in a daily run or backup missed
while the laptop was off). The 22:00 slot is deliberate: data.gov.in replaces
its snapshot at ~08:30 IST and only carries the current day, so an evening run
captures the finished day. The wrapper starts the `pgdata/` cluster when it is
down, sets `FPI_SKIP_PODMAN=1`, and uses a lock so cron and catch-up never
overlap. Logs land in `logs/cron-*.log`. The cloud VM uses the compose
`scheduler` instead, plus the host cron in
`docs/forecast/cloud-deployment-nirvana.md` §9–§10.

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

## Rebuild the Phase 2 name hygiene, price quarantine and gap ledger

```bash
cd services/forecast
DATABASE_URL="postgres://cropfresh:<POSTGRES_PASSWORD from .env>@localhost:5433/market_intel" \
  .venv/bin/python scripts/phase2_build.py --all
```

Steps: `--links` (`public.mandi_geo_link`: every state/district/market triple
matched to `mandi_geo` or recorded as unmatched with the reason; a mandi only
matches inside its own district, so `Gazipur` in Ghazipur district never takes
Hapur's coordinates), `--quarantine` (`market_intel.price_quarantine`: invalid
prices and robust-z spikes, flagged not deleted), `--arrivals`
(`market_intel.arrival_availability`), `--quality`
(`market_intel.commodity_mandi_data_quality`: row count, active date span,
missing-arrivals rate and price-spike share per commodity × mandi), `--gaps`
(`market_intel.calendar_gaps`: `upstream_gap` vs `ingest_gap` per contiguous
missing range), `--report` (read-only summary). Derived tables, rebuilt on every
run and recorded in `market_intel.hygiene_runs`. Names are enforced on write by
trigger `market_intel.trg_fpi_normalize_prices` (migrations
`017_canonical_names_hygiene.up.sql` and `018_gap_classification.up.sql`).

A gap day takes its class from `market_intel.v_gap_day_class`, the single place
the evidence lives: another series observed that day (`feed_live:`), a curated
source absence in `market_intel.known_upstream_gaps` (`known_upstream:`), or a
successful run that came back empty (`feed_covered:`) is `upstream_gap`;
anything else (`no_request_evidence`) is `ingest_gap` — the pipeline's own
stall until someone shows the source was asked. The 2025-11-07..2025-11-28 and
2026-04-22..2026-11-25 windows are curated upstream gaps.

`--quarantine` computes a per-series median and MAD over the whole store; at the
default 4 MB `work_mem` that one query can run for hours. Run it with
`PGOPTIONS="-c work_mem=1GB -c enable_nestloop=off"` (observed 4m28s on the
2026-12-11 store of 28.2M rows).

`--quarantine` computes a per-series median and MAD over the whole store; at the
default 4 MB `work_mem` that one query can run for hours. Run it with
`PGOPTIONS="-c work_mem=1GB -c enable_nestloop=off"` (observed 4m28s on the
2026-12-11 store of 28.2M rows).

## Run forecasts

```bash
cd services/forecast
.venv/bin/python -m app.forecasting.run          # generate + store forecasts
.venv/bin/python scripts/backtest.py --top 300 --folds 4 --recent-days 14
                                                 # backtest the serving pairs
.venv/bin/python scripts/evaluate_live.py        # forecast-vs-actual monitoring
.venv/bin/python scripts/backfill_evaluations.py --days 90
                                                 # fill evaluations missed by a gap
.venv/bin/python scripts/accuracy_report.py --days 30
                                                 # MAPE/MAE per commodity
.venv/bin/python scripts/data_quality.py         # data-quality checks + alerts
.venv/bin/python -m features.build               # v3 feature-store build (features.price_features)
.venv/bin/python -m features.build --states Karnataka
                                                 # scope one state; re-runs resume by upsert
```

## Deploy

See `docs/forecast/deployment_runbook.md` (start, health, manual runs,
restore, rollback). All compose services run `restart: unless-stopped` with
health checks; the scheduler runs inside compose. The dev-host fallback is
`deploy/local/fpi-cron.sh`, installed in this machine's crontab (daily 22:00,
backup 02:00, healthcheck every 15 minutes).

For a cloud VM (Nirvana Labs, single VM, HTTPS, PostgreSQL 18 restore,
nightly backups, cost comparison), see
`docs/forecast/cloud-deployment-nirvana.md`; the ready-to-use overlay,
Caddyfile, env template and scripts live in `deploy/nirvana/`.

## Database schema

The live database uses the `public` schema; the retired `market_intel.*` layout
is not used by the app.

- `public.mandi_prices` — reported mandi prices (live table)
- `public.daily_mandi_price_aggregates`, `public.*_master` — Phase 1 aggregates and masters
- `public.price_forecasts` — served forecasts with `evaluation_status`
  (VALIDATED / NOT_RECOMMENDED / UNTESTED), `model_version`,
  `data_cutoff_date`, `aggregation_method`
- `public.validated_price_forecasts` — view: gate-passing rows only
- `public.model_selection` — per-pair validation/holdout/naive MAPE
- `public.model_registry` — model versions, periods, statuses
- `public.forecast_actuals`, `public.job_alerts` — live monitoring and operational alerts
- `features.price_features` — Phase 2 feature store
- `backtests.*` — Phase 3 baseline runs, predictions, and metrics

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

Keeps 7 daily, 4 weekly, 3 monthly only when the cloud wrapper
(`deploy/nirvana/prune-backups.sh`) runs after it; the base `backup.sh` verifies
every dump but only deletes dumps older than 3 months. Every dump is integrity-
and size-checked. `restore.sh` resets only the `public` schema, so a multi-schema
dump (`features`, `backtests`) needs the clean whole-database restore in
`docs/forecast/cloud-deployment-nirvana.md` §7.3, not `restore.sh`.

## Known limitations

See `docs/forecast/known_limitations.md` — notably the unfillable
Apr–Nov 2026 source gap, UNTESTED pairs on short history, and that live
monitoring needs 2–4 weeks before "production-ready" claims.
