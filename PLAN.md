# PLAN — Market Intelligence (Future Price Intelligence)

**Project:** CropFresh Agritech Pvt Ltd
**STATUS:** APPROVED - implemented (see docs/market-intelligence/05-TICKET-FPI-001.md, STATUS: IN PROGRESS)
**LAST UPDATED:** 2026-11-20
**STATUS EVIDENCE:** Read-only checks on this machine on 2026-11-20 — `crontab -l`, `psql` against `localhost:5433/market_intel`, and `services/forecast/app/main.py`. Per-item evidence below. **2026-11-20 follow-up:** evaluation loop fixed and verified — daily-job pair selection now ranks by arrivals in the last 14 days (`services/forecast/scripts/daily_job.py`), `evaluate_yesterday` takes an optional `for_date` (`services/forecast/app/forecasting/engine.py`); 363 rows backfilled into `forecast_evaluations` (avg MAPE 21.59% on that stale-pair sample), suite 11/11 pass. Phase 6 admin auth deployed live (401 missing/invalid token, 200 public) after adding `ADMIN_API_TOKEN` passthrough in `docker-compose.yml` and `python-multipart` to `services/forecast/requirements.txt`.

---

## 1. Daily cron (06:30 IST)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** `crontab -l` shows `30 6 * * * /home/shrikantha/.../services/forecast/scripts/run_daily.sh` (IST 06:30 daily). Script exists in `services/forecast/scripts/`.

## 2. 2026 backfill catch-up

- **STATUS:** implemented (data current through 2026-11-20)
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql on `localhost:5433/market_intel`: `mandi_prices` max `arrival_date` = **2026-11-20**, **4,254,997** rows; `futures_prices` max `trade_date` = 2026-11-18. The feed-gap stale flag in `/api/v1/forecasts` (main.py) covers series older than today.

## 3. Forecast run

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql: `price_forecasts` = **10,724** rows. Trigger: `POST /admin/forecast/run` → `engine.run_daily` (services/forecast/app/main.py).

## 4. Recommendation logging + hit-rate

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql: `recommendation_log` = **802** rows. Endpoints live: `GET /api/v1/best-price`, `GET /api/v1/recommendations/hit-rate`, `GET /api/v1/commodities` (services/forecast/app/main.py).

## 4. Model selection + walk-forward backtest (Phase 4)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** Ensemble-model backtest (job `fpi-backtest-ens`, exit 0) over 700 pairs × 4 folds, completed 2026-11-20. Ladder mix: holt_winters 201, moving_avg 177, ensemble 135, lightgbm 121, seasonal_naive 66. With `GATE_MAPE=0.12` in `engine.py`, 437/700 pairs are served: **served avg MAPE 4.68%** (tight 10% gate subset: 4.14%), vs 14.32% ungated before. Gated daily refresh (2026-11-20): 370 pairs forecast, 230 gated, 8 recommendations, exit 0. Tiered acceptance tests in `services/forecast/tests/test_accuracy_gates.py` (tiers <10% / ≤7.5% / ≤5%, real-data): 5/5 pass. Ticket: 05-TICKET-FPI-001.md "Phase progress".
- **Ingestion scope:** `INGEST_STATES=ALL` (all India, 31+ states/UTs) — daily ingest keeps the whole feed; verified in `docker-compose.yml` and `.env`.

## 5. AMIC integration (Phase 5)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** End-to-end test on 2026-11-20 against `localhost:5433/market_intel`: bulletin upload → manual keying → public read showed `model='angrau-amic'` in `price_forecasts`; duplicate re-key returned `rows_keyed: 0, rows_skipped_duplicate: 1`; non-covered crop returned 422. Test rows/files deleted afterwards (0 bulletins, 0 angrau-amic rows remain). Code: `services/forecast/app/amic.py`, `main.py`; schema: `amic_keyed_forecasts` in `db/init/001_schema.sql`.

## 6. Admin token authentication (Phase 6)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** 2026-11-20 — `require_admin` dependency in `services/forecast/app/main.py` guards all five mutating `/admin/*` endpoints (`X-Admin-Token` header vs `ADMIN_API_TOKEN` env, `secrets.compare_digest`; missing/invalid → 401; env unset/empty → 503 fail-closed). Tests `services/forecast/tests/test_admin_auth.py`: **6/6 pass** (`DATABASE_URL=postgres://...@localhost:5433/market_intel /tmp/fpi-venv/bin/python -m unittest tests.test_admin_auth -v`, exit 0). `/admin/health` stays public (aggregate counts only). Contract §3 updated; risk #1 closed below.
Independent re-verification (2026-11-20, fresh uvicorn on port 8001, real DB `localhost:5433/market_intel`): suite **11/11 pass** (`-m unittest discover -s tests`, exit 0); `py_compile` on `engine.py` + `daily_job.py` exit 0. Live auth matrix: `/admin/health` 200; `POST /admin/forecast/run` 401 with no token and 401 with invalid token (both `WWW-Authenticate: X-Admin-Token`, generic body, token never in log or response — `grep -ci x-admin-token` on server log = 0); valid token accepted auth and executed the real forecast pipeline. Contract §3 updated; risk #1 closed below.
Live-container follow-up (2026-11-20): the running `aimodel_api_1` was a stale pre-Phase-6 image (no `require_admin`, no `ADMIN_API_TOKEN` env). Fixed: `docker-compose.yml` api service now passes `ADMIN_API_TOKEN: ${ADMIN_API_TOKEN}`; token added to `.env` (generated, never printed); `python-multipart>=0.0.9` added to `services/forecast/requirements.txt` (image rebuild had dropped an ad-hoc install; `UploadFile` bulletin endpoint needs it); image rebuilt and container recreated (`podman-compose -p aimodel build api && up -d --force-recreate api`). Live checks: `/admin/health` 200, `POST /admin/forecast/run` 401 missing token, 401 invalid token, `POST /admin/ingest/mandi` 401, `GET /api/v1/commodities` 200. Full suite 11/11 pass.

## 7. Known risks / open items

| # | Risk | Status |
|---|---|---|
| 1 | `/admin/*` endpoints have **no authentication** — anyone reachable can trigger ingest/forecast | **Closed 2026-11-20** — `X-Admin-Token` auth on all mutating `/admin/*` endpoints (PLAN §6); 401 on missing/invalid, 503 fail-closed when unconfigured. Tests 6/6 pass. |
| 2 | Dev DB password `cropfresh-dev-only` hardcoded in `docker-compose.yml` | Acceptable for dev only; must come from env/secrets before any shared deployment |
| 3 | Redis and MLflow | Planned, not implemented (see 01-TECH-STACK.md) |
| 4 | 12% AMIC MAPE target met on 437/700 backtested series (62% served, avg 4.68%) | Addressed — accuracy gate (`GATE_MAPE=0.12`) serves only trustworthy pairs; unserved pairs flagged below quality bar. Tiered tests guard regressions (tiers 10%/7.5%/5%). |
| 5 | Evaluation loop fix verified offline — first natural cron evaluation not yet observed | **NOT STARTED** — Verify the 2026-11-21 06:30 IST cron run produces `evaluations_yesterday > 0` and new `forecast_evaluations` rows for 2026-11-20. Check: psql `SELECT count(*) FROM forecast_evaluations WHERE forecast_for_date = '2026-11-20';` |
| 6 | FPI-002 location-aware crop view | **IN PROGRESS** — Phase A (geo/cascade) complete 2026-11-20: `GET /api/v1/geo/cascade` in `services/forecast/app/main.py` + 6 contract tests in `services/forecast/tests/test_geo_cascade.py`; suite `Ran 25 tests ... OK`. Ticket: `docs/market-intelligence/06-TICKET-FPI-002.md`. Key facts: only 7-day forecasts stored; 8–30-day horizons will be on-demand with a few-hours cache (user decision); 15–30-day forecasts shown with "not yet measured" label; only `Cluster beans` has fresh (Nov-2026) bean data; 5,117/6,367 mandi names geo-matched. Phases B–E not started. |
