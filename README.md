# CropFresh — Future Price Intelligence (Market Intelligence module)

Price intelligence for Indian mandi markets: daily ingestion from data.gov.in,
walk-forward backtested forecasts per (commodity, mandi), and a farmer-facing
dashboard. **Advisory only** — it never touches settlement, the 0% farmer
commission, platform margin or payment logic (AGENTS.md §6).

Canonical docs live in [`docs/market-intelligence/`](docs/market-intelligence/);
live implementation status in [`PLAN.md`](PLAN.md).

## Architecture (one screen)

```
data.gov.in (mandi prices) ──┐
NCDEX futures ───────────────┤   scheduler (06:30 IST daily)
AMIC bulletins (MinIO/Silo) ─┘        │
                                      ▼
   db: TimescaleDB (Postgres 16) ◄─ api: FastAPI (port 8000)
        │  mandi_prices / price_forecasts / model_selection / job_alerts
        ▼
   dashboard: Next.js 15 (port 3100) — server-side proxy to the API
```

- `services/forecast` — FastAPI API + ingestion + forecasting + daily job
- `services/dashboard` — Next.js dashboard (`FPI_API_URL` points at the API)
- `db/init/*.sql` — schema, applied on first `up` (004/005 are idempotent
  migrations for existing databases)

## Quickstart (Podman; Docker works identically)

```bash
cp .env.example .env          # then fill in POSTGRES_PASSWORD, MINIO_ROOT_PASSWORD,
                              # DATA_GOV_API_KEY, ADMIN_API_TOKEN (openssl rand -hex 32)
podman compose -f docker-compose.yml up -d --build
curl http://localhost:8000/admin/health   # db + coverage + recent alerts
open http://localhost:3100                # dashboard
```

Run the daily job once by hand (also what the `scheduler` container runs):

```bash
podman compose -f docker-compose.yml run --rm scheduler python scripts/run_daily.sh
```

## Hosting shape (FPI-003)

- Every service has `restart: unless-stopped`; the scheduler runs **inside the
  API image** (`scripts/scheduler.py`, `FPI_RUN_HOUR_IST=6:30`).
- Failures land in `job_alerts` and surface at `GET /admin/health`
  (`coverage`, `recent_alerts`); no shell access needed to see an outage.
- Data health (stale feed, date gaps, mandi-name spelling splits):
  `python scripts/data_health.py` (exit 1 + a job_alerts row when unhealthy).
- Backups: `services/forecast/scripts/backup.sh` (pg_dump → gzip →
  `backups/`, keeps 14; schedule via host cron). Restore:
  `gunzip -c <dump>.sql.gz | psql "$DATABASE_URL"`.
- Rollback: `podman compose down` → fix → `up -d --build`; the db volume is
  untouched by rebuilds. Keep the previous image tag to retag if a build is bad.
- Secrets come from the environment/`.env` only; `CORS_ORIGINS` lists the
  browser origins allowed to call the API.

## Development

```bash
# API tests (unittest; a local Postgres on 5433 must be reachable)
cd services/forecast
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
DATABASE_URL=postgresql://cropfresh:...@localhost:5433/market_intel \
  .venv/bin/python -m unittest discover -s tests -t . -v

# Dashboard
cd services/dashboard && npm ci && npm run build
```

CI (`.github/workflows/ci.yml`) runs the forecast tests against a
TimescaleDB service container, builds the dashboard, and lints the compose
file and Dockerfiles.

Honest-score note: the served gate reads the **held-out** backtest MAPE
(`model_selection.holdout_mape`, final fold, never used for model selection)
against the seasonal-naive baseline (`naive_mape`); pairs with no held-out
score are not served (opt in with `FPI_SERVE_UNGATED=1`). Forecasts can fall —
the old non-decreasing clamp is gone (FPI-003).
