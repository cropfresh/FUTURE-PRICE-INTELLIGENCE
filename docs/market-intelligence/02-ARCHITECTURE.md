# FUTURE PRICE INTELLIGENCE — ARCHITECTURE

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** APPROVED - implemented (see 05-TICKET-FPI-001.md, STATUS: IN PROGRESS; FPI-003 hosting/alerting changes below, 07-TICKET-FPI-003.md)
**LAST UPDATED:** 2026-12-16
**STATUS EVIDENCE:** 2026-12-16 — §3 records the one-database/one-training-window data scope rule; live psql on 127.0.0.1:5433/market_intel: mandi_prices min arrival_date 2020-01-01, max 2026-12-16, 31,861,955 rows.
**STATUS EVIDENCE:** 2026-12-10 — compose defines six services (`db`, `redis`, `minio`, `api`, `scheduler`, `dashboard`), all `restart: unless-stopped`; the scheduler runs `scripts/scheduler.py` from the API image at 22:00 IST (`FPI_RUN_HOUR_IST`; moved from 06:30 because data.gov.in resets its snapshot at ~08:30 IST and only holds the current day); failures/alerts flow to `job_alerts` and `GET /admin/health` (`coverage`, `recent_alerts`); `scripts/backup.sh` does pg_dump → gzip with 14-dump retention. Verified in `docker-compose.yml` + FPI-003 tests.

---

## 1. Component diagram

```
                       ┌──────────────────────────────────────────────┐
                       │        Forecast Service (FastAPI, Python)     │
   External sources    │                                              │
   ───────────────     │  ┌──────────┐  ┌──────────┐  ┌────────────┐  │
data.gov.in ───────────┼─►│ Ingestion │─►│ Postgres │─►│ Forecast   │  │
  (daily mandi prices) │  │ jobs      │  │ + Time-  │  │ jobs       │  │
NCDEX bhavcopy ────────┼─►│ (Prefect/ │  │ scaleDB  │  │ (statsmods │  │
  (EOD futures)        │  │  cron)    │  └──────────┘  │  /LightGBM)│  │
ANGRAU AMIC PDFs ──────┼─►│           │                └─────┬──────┘  │
  (manual upload)      │  └──────────┘                      │         │
                       │        ┌──────────┐  ┌───────────▼───────┐ │
                       │        │  Redis   │  │ MLflow (metrics:  │ │
                       │        │  (cache) │  │ MAE/MAPE)         │ │
                       │        └──────────┘  └───────────────────┘ │
                       │         REST API: /prices/*  /forecasts/*  │
                       └──────────────────────┬─────────────────────┘
                                              │
                            ┌─────────────────┴─────────────────┐
                            │   Dashboard (Next.js + Recharts)   │
                            │  forecast vs actual, futures strip │
                            └───────────────────────────────────┘
```

## 2. Components

### 2.1 Ingestion jobs
- **mandi-daily**: fetch data.gov.in resource `9ef84268-...` once per day → upsert into TimescaleDB hypertable; dedup on `(commodity, mandi, arrival_date)`; each row keeps `arrival_date` so the UI can label data as "as reported on <date>". Verified live 2026-11-19; API ignores `limit` (~10 rec/page), read-timeouts Python's default UA (curl-style UA required), 429 backoff built in.
- **ncdex-eod**: **verified working route (2026-11-19)** — `GET https://www.ncdex.com/markets/bhavcopy?file_type_both=final&type_both=bhavcopy&bhavcopy_for=both&filedate_both=<YYYY-MM-DD>&format_both=csv_file` returns a zip with `FO_<DDMMYY>_FINAL.csv` (FUTCOM rows: symbol, expiry MM/DD/YYYY, closing price in RS/QUINTAL). Download EOD → parse FUTCOM rows → upsert into `futures_prices`.
- **amic-manual**: operator uploads AMIC PDF bulletins to object storage; a parser (or manual keying for v1) stores forecast rows tagged `source=ANGRAU-AMIC`.
- **Health/alerting (FPI-003)**: ingest/job failures and coverage problems (feed stale, date gaps, mandi-name spelling splits) write `job_alerts` rows (`app/health.py`, `scripts/alert.py`, `scripts/data_health.py`) and surface at `GET /admin/health`; the daily shell wrapper (`run_daily.sh`) logs outside `/tmp` and exits non-zero on failure so the scheduler's restart policy kicks in.

### 2.2 Forecast jobs
- Per `(commodity, mandi)` series: select model — SARIMA/ETS baseline first, LightGBM with lags/calendar/weather features when history is sufficient.
- Output stored as `CommodityPriceForecast` rows with confidence interval and `historical_accuracy` (measured MAPE from MLflow, benchmarked against AMIC's 86.54–96.38%).
- **Daily evaluation**: yesterday's forecast vs actual actual price written back as metrics — closes the accuracy loop.

### 2.3 API (FastAPI)
Single service exposing the module (see `04-API-CONTRACT.md`). When the main CropFresh platform backend is identified, this service can move behind it as an internal forecast service.

### 2.4 Dashboard (Next.js)
Reads only from the API. Pages: price history + current prices, forecast with confidence bands, futures strip, data-freshness labels. Mobile-first for farmer-facing views.

## 3. Data flow (forecast lifecycle)

**Data scope (2026-12-16):** all data and all model training use only the permanent CropFresh database — `postgres://cropfresh@127.0.0.1:5433/market_intel` on the `pgdata/` cluster — which holds the full 2020–2026 archive (2020-01-01 to today; 31,861,955 `mandi_prices` rows, max `arrival_date` 2026-12-16). Never read from or train on any other database, seed, fixture or external source; train on this database only (AGENTS.md §6 rule 7).

1. 06:00 IST — `mandi-daily` ingests yesterday's reported prices.
2. 22:00 IST — `forecast-daily` ingests the finished day and regenerates forecasts up to +30 days; stores with CI + accuracy. **FPI-003:** forecasts may fall (no non-decreasing clamp); only pairs with a held-out backtest MAPE ≤ `GATE_MAPE` (12%) are generated — `run_daily` skips untested pairs unless `FPI_SERVE_UNGATED=1`.
3. 06:40 IST — evaluation job records MAE/MAPE per model/commodity in MLflow; latest accuracy is surfaced via API.
4. EOD — `ncdex-eod` updates futures strip.
5. On demand — dashboard reads current + forecast data; cache TTL: current prices 1h, forecasts 6h.
6. **FPI-003 hosting:** the daily sequence (backfill → `daily_job.py` → retention → data-health) runs inside the compose `scheduler` service (same image as the API) at `FPI_RUN_HOUR_IST` (default 22:00 IST), not on a laptop cron; `scripts/backup.sh` covers DB backups.

## 4. Non-functional

| Concern | Approach |
|---|---|
| Data freshness | Never present reported prices as live; always show `arrival_date` |
| Low bandwidth | Forecast responses capped at 30-day horizon; no client-side model |
| Failure mode | If ingestion or forecast job fails, API serves last known forecast flagged `stale: true` with its date — never silently hides data. FPI-003: job failures and data gaps additionally land in `job_alerts` + `/admin/health`, and pairs without held-out backtest evidence are hidden (fail-closed) rather than served ungated. |
| Secrets | data.gov.in API key via environment variable / Vault, never in code |
| Scale | Single service, single Postgres; split only when platform backend needs it |
