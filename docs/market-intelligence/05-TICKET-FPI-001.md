# TICKET: FPI-001 — Future Price Intelligence MVP

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Date:** 2026-11-19

**STATUS:** APPROVED - implemented
**STATUS EVIDENCE:** 2026-11-20 — ensemble backtest (700 pairs × 4 folds, exit 0) + accuracy gate `GATE_MAPE=0.12`: served 437/700 pairs, avg MAPE **4.68%** (was 14.32% ungated). Tiered acceptance tests 5/5 pass (`services/forecast/tests/test_accuracy_gates.py`). Ingestion widened to all India (`INGEST_STATES=ALL`). Gated daily refresh: 370 pairs forecast, 230 gated, 8 recommendations. Phase 4 complete. **Evaluation loop fixed and verified 2026-11-20:** the daily job's pair selection ranked by all-time row count (picked dormant pairs whose last data was April 2026), so forecasts never targeted dates with live actuals and `forecast_evaluations` could never fill. `top_pairs` now ranks by arrivals in the last 14 days; `evaluate_yesterday` accepts an optional `for_date` for backfill. Daily job re-run: 20 recent pairs forecast (targets 2026-11-20…26), 267 gated; historical backfill wrote **363 rows** to `forecast_evaluations` (avg MAPE 21.59% on that small stale-pair sample — not comparable to the gated 4.68% served figure). Suite 11/11 pass. First natural cron evaluation: 2026-11-21 06:30 IST — **verify then that the cron run reports `evaluations_yesterday > 0`** (STATUS: NOT STARTED; check `SELECT count(*) FROM forecast_evaluations WHERE forecast_for_date = '2026-11-20';`). Phase 6 (admin token auth, `X-Admin-Token` on mutating `/admin/*`): 6/6 tests pass (`tests/test_admin_auth.py`), deployed and verified live (401 on missing/invalid token, 200 public). **2026-12-10 (schedule):** the daily job moved 06:30 → **22:00 IST** in cron, `docker-compose.yml` and `services/forecast/scripts/scheduler.py`: data.gov.in replaces its snapshot at ~08:30 IST and only holds the current day, so a morning run after 08:30 loses the previous day's arrivals (observed 2026-12-10). See PLAN.md §17.

**Phase progress (updated 2026-11-20):**
Phase 0 done, Phase 1 done, Phase 2 done, Phase 3 done, **Phase 4 done (completed 2026-11-20)**.
Remaining: Phase 5 (AMIC integration) also implemented and verified — see PLAN.md §5.
Phase 6 (admin token auth on all mutating `/admin/*` endpoints) implemented and verified 2026-11-20 — see PLAN.md §6.

Phase 4 completion evidence (2026-11-20): full-data backtest over the backfilled dataset (4.25M mandi_prices rows) tested **620/620 series × 4 folds** (walk-forward). Result: best-model avg MAPE **14%** (baseline pre-backfill: 15.82% over 349 series); **364/620 series under the 12% AMIC target**. Model mix: moving_avg 238, holt_winters 210, lightgbm 92, seasonal_naive 80 (lightgbm no longer dominant on the fuller dataset). Verified via psql against `localhost:5433/market_intel`: `SELECT COUNT(*), ROUND(AVG(mape),2) FROM model_selection` → 620, 0.14. Daily forecast refresh after selection: 600 pairs forecast, 8 recommendations logged (job `fpi-daily-refresh`, exit 0). `forecast_evaluations` still 0 rows — first yesterday-actual match lands from the next cron run (2026-11-21 06:30 IST). 12% target met on 59% of series; full-target coverage remains open.

Progress (2026-11-19): Phase 0 done (compose, schema), Phase 1 done (mandi-daily verified live + idempotent), NCDEX EOD ingestion verified (107 futures rows stored from 18/11/2026 bhavcopy), Phase 2 baseline forecasting engine live (Holt-Winters, 7-day horizon, CI + accuracy fields), full mixed API (prices/current, prices/history, forecasts, futures, forecasts/accuracy, admin endpoints) verified via TestClient against a real Postgres. Phase 3 dashboard pages built (current/history, forecast, futures, accuracy + best-price). Phase 4 (superseded by the 2026-11-20 numbers above): LightGBM (lag + rolling + calendar features, ≥90d gate) added to the ladder and walk-forward harness; pre-backfill baseline MAPE was 15.95% across 349 series.

Per CropFresh rule 8: implementation does not begin until you explicitly say go.

## Decisions (2026-11-19)

1. **Backend:** FastAPI is the backend — it stands alone, no gateway in front (answer to Q1).
2. **Coverage:** NOT a few pilot pairs — **all commodities (all types of vegetables and other mandi-traded items) across Karnataka, Andhra Pradesh and Tamil Nadu**. Exact commodity names are taken as they arrive from the data.gov.in feed (e.g. `Bengal Gram(Gram)(Whole)`, `Bajra(Pearl Millet/Cumbu)`, `Soyabean`); the ingestion backfill enumerates the full list per state and stores it in a `commodities` reference table. Forecast jobs then run per `(commodity, mandi)` pair where history is sufficient — pairs with thin history get baseline (SARIMA/ETS) or no forecast (API 404), per the "never fabricate" rule.
3. **API key:** Registered and available. **Verified working 2026-11-19**: resource `9ef84268-...` returned HTTP 200 with fresh same-day data (11,153 records for 19/11/2026, including Andhra Pradesh rows). Notes: (a) the `filters[state]` parameter returned 0 records on every variant tried — filter client-side / in Postgres instead; (b) the shared documentation sample key hits "Rate limit exceeded" (HTTP 429) after a few rapid calls, so the ingestion job must paginate with backoff and respect per-key rate limits.
4. **Deployment:** Decided later. The service is designed container-first (Docker Compose locally) so the host choice stays open.

---

## 1. Goal

Stand up the Future Price Intelligence module per `01-TECH-STACK.md` and `02-ARCHITECTURE.md`: daily mandi price ingestion, baseline forecasting with measured accuracy, futures strip, and a read-only dashboard.

## 2. In scope (MVP)

1. **Infra** — Docker Compose: Postgres + TimescaleDB, Redis, FastAPI service, Next.js dashboard, MLflow (light).
2. **Schema** — the five tables from `03-DATA-MODEL.md` with their unique indexes; Timescale hypertables for `mandi_prices` and `price_forecasts`.
3. **Ingestion** — `mandi-daily` job against data.gov.in resource `9ef84268-d588-465a-a308-a864a43d0070` (API key from env/Vault); idempotent upsert. NCDEX EOD bhavcopy job.
4. **Forecasting** — per `(commodity, mandi)`: SARIMA/ETS baseline first; LightGBM when history is sufficient. Store forecast + CI + measured `historical_accuracy`. Daily evaluation writes `forecast_evaluations`; metrics logged to MLflow.
5. **API** — the six endpoints from `04-API-CONTRACT.md`, including `stale` flagging and 404 (never fabricate a forecast).
6. **Dashboard** — pages: current + historical prices (with "as reported on <date>" labels), forecast vs actual with confidence bands, futures strip, accuracy page. Mobile-first.
7. **AMIC** — bulletin upload endpoint + metadata table only. PDF parsing is **out of MVP** (manual keying into `price_forecasts` with `model=angrau-amic`).

## 3. Out of scope (MVP)

- AMIC PDF auto-parsing; deep learning models (TFT); weather data pipelines (weather features are noted in the stack but arrive after baselines); auth for dashboard users; integration behind the main CropFresh platform backend (backend identity not yet defined — open question).

## 4. Acceptance criteria

- [ ] Running `docker compose up` starts the full stack locally.
- [ ] One manual `mandi-daily` run ingests real data.gov.in data for Karnataka/AP/TN; re-running the same day changes nothing (idempotent).
- [ ] Forecast endpoint returns CI + `historical_accuracy` for any commodity–mandi pair with ≥ 90 days of history; returns 404 otherwise.
- [x] Evaluation job populates `forecast_evaluations` once actuals exist; accuracy endpoint matches MLflow numbers. *(Loop verified 2026-11-20: 363 rows backfilled after fixing daily-job pair selection to rank by recent activity — see STATUS EVIDENCE.)*
- [ ] Dashboard at 390px width shows all four pages with freshness labels; `stale: true` is visibly surfaced.
- [ ] All reported prices display `arrival_date`; no UI anywhere labels reported prices as "live" or "today's prediction".

## 5. Open questions — ANSWERED (see Decisions above)

## 6. Dependencies

- data.gov.in API key — registered; rate limits must be respected in the ingestion job
- Network egress to api.data.gov.in, ncdex.com from the runtime
- Deployment host — decision deferred
