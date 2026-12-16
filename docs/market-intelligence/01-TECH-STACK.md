# FUTURE PRICE INTELLIGENCE — TECH STACK

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** APPROVED - implemented (see 05-TICKET-FPI-001.md, STATUS: IN PROGRESS; 2026-11-25 FPI-003: Silo replaces the unobtainable MinIO image, scheduler runs in the API image)
**LAST UPDATED:** 2026-12-16
**STATUS EVIDENCE:** 2026-12-16 — §6 records the one-database/one-training-window rule; live psql on 127.0.0.1:5433/market_intel: mandi_prices min arrival_date 2020-01-01, max 2026-12-16, 31,861,955 rows.
**STATUS EVIDENCE:** 2026-12-10 — `docker-compose.yml` uses `docker.io/pgsty/silo` (drop-in fork; same `server /data` command, `MINIO_ROOT_*` env, S3 API) because `minio/minio` was removed from Docker Hub in Sep 2026 and `quay.io/minio/minio` requires auth; the compose `scheduler` service runs `scripts/scheduler.py` from the API image at `FPI_RUN_HOUR_IST` (22:00 IST default; moved from 06:30 on 2026-12-10 because data.gov.in replaces its snapshot at ~08:30 IST and only exposes the current day).

---

## 1. Stack summary

| Layer | Technology | Why |
|---|---|---|
| Forecasting engine | Python 3.12, pandas/Polars, statsmodels, LightGBM | SARIMA/ETS baselines for seasonal mandi series; gradient boosting with lags + calendar/weather features beats neural nets at this data volume; trains on CPU in seconds |
| Serving layer | FastAPI (Python) | Same language as the models; async; auto OpenAPI docs; wraps forecasts and data.gov.in ingestion |
| Database | PostgreSQL + TimescaleDB | Price series is time-series: `(commodity, mandi, date)` hypertable, daily dedup on sync; cheap downsampled rollups for trends |
| Cache | Redis | **Planned, not implemented.** Hot caches: latest prices, published forecasts |
| Object storage | S3-compatible (MinIO locally, S3 in prod) | AMIC PDF bulletins (manual/periodic ingestion — no API exists). **2026-11-25:** the `minio/minio` image is no longer on Docker Hub (Sep 2026) and `quay.io/minio/minio` requires auth; compose uses the maintained drop-in fork `docker.io/pgsty/silo` (same `server /data` command, `MINIO_ROOT_*` env, S3 API, on-disk format). |
| Orchestration | Prefect (or plain cron early on) | Daily jobs: data.gov.in fetch → upsert → refresh forecasts → evaluate forecast error; separate EOD job for NCDEX bhavcopy. Airflow is overkill for one module. **2026-11-25 (FPI-003):** the daily job now runs inside the API image as the compose `scheduler` service (`scripts/scheduler.py`, `FPI_RUN_HOUR_IST`); host cron is the fallback for non-container dev. **2026-12-10:** default moved 06:30 → 22:00 IST — the feed resets at ~08:30 IST and only carries the current day, so a morning run loses the previous day's late arrivals. |
| Model tracking | MLflow (light usage) | **Planned, not implemented.** Log MAE/MAPE per model per commodity so "forecast confidence / historical accuracy" in `CommodityPriceForecast` is measured, not invented |
| Dashboard | Next.js + Recharts | Forecast vs actual lines, confidence bands, "as reported on <arrival_date>" staleness labels, NCDEX futures strip. Must render on low-end phones for farmer-facing views |
| Testing | pytest (backend), Playwright (dashboard e2e) | Standard tooling for both units |

## 2. Environments and container tooling (decision, 2026-11-19)

- **All environments (local + testing):** TimescaleDB (Postgres 16) container from `docker-compose.yml`, run with **Podman** (`podman compose -f docker-compose.yml up -d`), not Docker. Supabase was removed 2026-11-19 — the database is always the local container.

## 3. Explicitly deferred

- **Deep learning (PyTorch / Temporal Fusion Transformer)** — excluded until statistical + LightGBM baselines are proven. Benchmark to beat: AMIC's reported 86.54–96.38% forecast accuracy.
- **Airflow / Kafka / Spark** — no streaming or multi-team pipeline needs at module scale.

## 4. Deployment shape (decision)

Start as a **single Python service** (models + API + scheduler together) — simplest to run. Split into a separate forecast service behind the main CropFresh platform backend only when the platform team needs it.

## 5. External data sources (fixed)

| Source | Used for | Integration mode |
|---|---|---|
| data.gov.in resource `9ef84268-d588-465a-a308-a864a43d0070` (Current Daily Mandi Prices) | Historical + current mandi prices | Daily batch fetch via API key; updates once per day, not real-time |
| NCDEX (bhavcopy / EOD data) | Commodity futures prices by expiry | EOD batch job; no real-time feed |
| ANGRAU AMIC (Lam, Guntur) | Verified seasonal forecasts, 11 crops only (no perishables) | Manual/periodic ingestion of PDF bulletins into object storage; forecast accuracy 86.54–96.38% recorded per crop |
| Own models (statsmodels / LightGBM) | Forecast prices for all other commodity–mandi pairs | Generated in-house daily |

## 6. Constraints carried over from CropFresh rules

- Preserve business model: 0% farmer commission, 4–8% platform margin, UPI payments, QR traceability, AI + human quality verification. Price intelligence is read-only supporting data — it does not alter settlement or commission logic.
- Farmer-facing views must work on low bandwidth; forecast payloads stay small (JSON, max 30-day horizon per request).
- **One database, one training window (2026-12-16):** every read and every model training run uses only the permanent CropFresh database (`postgres://cropfresh@127.0.0.1:5433/market_intel` on the `pgdata/` cluster), which holds the full 2020–2026 archive — 2020-01-01 to today, 31,861,955 `mandi_prices` rows at check, max `arrival_date` 2026-12-16. Never use any other database, seed, fixture or external source for training; train on this database only.
