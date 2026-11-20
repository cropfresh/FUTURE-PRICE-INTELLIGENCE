# TICKET: FPI-001 — Future Price Intelligence MVP

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Date:** 2026-11-19

**STATUS:** IN PROGRESS

**Phase progress (updated 2026-11-20):**
Phase 0 done, Phase 1 done, Phase 2 done, Phase 3 done, Phase 4 done (verified numbers).
Remaining: cron scheduling installed (daily 06:30 IST via `scripts/run_daily.sh`),
2026 ingestion caught up to 2026-11-20, daily forecast run completed (300 pairs, 8 recommendations logged).

Progress (2026-11-19): Phase 0 done (compose, schema), Phase 1 done (mandi-daily verified live + idempotent), NCDEX EOD ingestion verified (107 futures rows stored from 18/11/2026 bhavcopy), Phase 2 baseline forecasting engine live (Holt-Winters, 7-day horizon, CI + accuracy fields), full mixed API (prices/current, prices/history, forecasts, futures, forecasts/accuracy, admin endpoints) verified via TestClient against a real Postgres. Phase 3 dashboard pages built (current/history, forecast, futures, accuracy + best-price). Phase 4 done: LightGBM (lag + rolling + calendar features, ≥90d gate) added to the ladder and walk-forward harness; baseline MAPE 16.23% → 15.95% best-model across 349 series (12% AMIC target not yet met — recent-data backfill is the binding constraint). Remaining: 2026 backfill completion, cron scheduling, daily forecast runs across all pairs.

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
- [ ] Evaluation job populates `forecast_evaluations` once actuals exist; accuracy endpoint matches MLflow numbers.
- [ ] Dashboard at 390px width shows all four pages with freshness labels; `stale: true` is visibly surfaced.
- [ ] All reported prices display `arrival_date`; no UI anywhere labels reported prices as "live" or "today's prediction".

## 5. Open questions — ANSWERED (see Decisions above)

## 6. Dependencies

- data.gov.in API key — registered; rate limits must be respected in the ingestion job
- Network egress to api.data.gov.in, ncdex.com from the runtime
- Deployment host — decision deferred
