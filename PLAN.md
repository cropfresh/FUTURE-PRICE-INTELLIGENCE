# PLAN — Market Intelligence (Future Price Intelligence)

**Project:** CropFresh Agritech Pvt Ltd
**STATUS:** APPROVED - implemented (see docs/market-intelligence/05-TICKET-FPI-001.md, STATUS: IN PROGRESS; FPI-002 complete; FPI-003 implemented 2026-11-25)
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** Read-only checks on this machine on 2026-11-20 — `crontab -l`, `psql` against `localhost:5433/market_intel`, and `services/forecast/app/main.py`. Per-item evidence below. **2026-11-20 follow-up:** evaluation loop fixed and verified — daily-job pair selection now ranks by arrivals in the last 14 days (`services/forecast/scripts/daily_job.py`), `evaluate_yesterday` takes an optional `for_date` (`services/forecast/app/forecasting/engine.py`); 363 rows backfilled into `forecast_evaluations` (avg MAPE 21.59% on that stale-pair sample), suite 11/11 pass. Phase 6 admin auth deployed live (401 missing/invalid token, 200 public) after adding `ADMIN_API_TOKEN` passthrough in `docker-compose.yml` and `python-multipart` to `services/forecast/requirements.txt`. **2026-11-25 (FPI-003):** honest-score + hosting fixes implemented and offline-verified — see §10; full suite `Ran 54 tests` on a clean Postgres 18 (18 data-dependent failures pre-exist on an empty DB; all 6 new FPI-003 regression tests pass); backtest re-run on the real DB and hosting deploy still pending (ticket §5).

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
- **SUPERSEDED 2026-11-25 (FPI-003):** the 437/700 @ 4.68% numbers above are **selection-fold** scores (model + gate chosen on the scored folds) and are optimistic — a 2026-11-25 review measured 13.5% over all 817 pairs and 21.6% avg on 363 real forecast-vs-actual rows. The served gate now reads `model_selection.holdout_mape` (held-out final fold) vs the 12% gate; requires re-running `scripts/backtest.py` on the real DB (§10).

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

## 8. FPI-002 Phase B — horizon accuracy + horizon-30 generation

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** 2026-11-20 — Schema: `forecast_evaluations.horizon_days` (+ `ALTER ... ADD COLUMN IF NOT EXISTS`), new `horizon_selection` and `price_forecasts_archive` tables in `db/init/001_schema.sql`, applied live on `localhost:5433/market_intel` (verified via psql `information_schema` + `\d`). B1: `services/forecast/scripts/backtest_horizons.py` (14-day walk-forward, 4 folds, buckets 1-3/4-7/8-14); backfill `--limit 400` → `{pairs_scored: 236}`; bucket avg MAPE 4.3% / 5.7% / 6.3%. B2: `FPI_HORIZON_DAYS` in `services/forecast/app/config.py` (default 7, clamped 1–30), consumed by `engine.run_daily` (horizon reported in its result dict); `evaluate_yesterday` stores per-row `horizon_days`. Retention: `services/forecast/scripts/retention.py` moves rows older than `--keep-days` (`DEFAULT_KEEP_DAYS = 60`, retention.py:22; cutoff recomputed each run at retention.py:26) into `price_forecasts_archive` in one transaction; dry-run shows 371,430 eligible rows, 0 moved (dry-run only — no rows archived). Tests: `tests/test_phase_b.py` 4/4 pass; full suite now `42 passed, 17 warnings` (pytest; includes Phase C's 13 crop-view tests, 0 skips). Ticket: 06-TICKET-FPI-002.md STATUS EVIDENCE.

## 9. FPI-002 Phase C — crop-view endpoint

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** 2026-11-20 — `GET /api/v1/crop-view` implemented in `services/forecast/app/main.py` + `services/forecast/app/crop_view.py`. Origin = lat+lon (wins) or mandi name (geo-resolved); without an origin, state/district filter required (422). Evidence filter aligned with `recommend.py`: `MIN_REPORTING_DAYS = 2` with adaptive `least(...)` fallback (crop_view.py:29-31, 88-92) — a rigid 5-day filter dropped every real Tomato mandi (top mandis report 1 day/30), caught in smoke test and fixed. Confidence labels from `horizon_selection` bands only (≤5% high / ≤8% medium / ≤12% low; no backtest or days > 14 → "not yet measured"; above `engine.GATE_MAPE` 12% → pair moved to `gated`, hidden with reason). Distance/net-price ranking reuses `recommend._haversine_km` (Python-side; no SQL haversine exists). 25-entry payload cap. Contract §1.9 added to `04-API-CONTRACT.md`. Tests: `tests/test_crop_view.py` 13/13; full suite `42 passed, 17 warnings in 17.10s`. Live smoke: state mode → 10 nearby, rank 1 Madanapalli APMC ₹2600 (arrival 2026-11-19, stale false, 7 forecast rows); origin mode (lat 13.6, lon 78.5, r300) → 10 nearby, 94.0 km, net ₹2506. Unknown commodity → 404 checked before the location-required 422.

## 10. FPI-003 — honest score, data health, hosting readiness

- **STATUS:** APPROVED - implemented (live-data re-run + deploy pending)
- **LAST UPDATED:** 2026-11-25
- **STATUS EVIDENCE:** 2026-11-25 — `cd services/forecast && DATABASE_URL=postgresql://...@127.0.0.1:5433/market_intel .venv/bin/python -m unittest discover -s tests -t .` → `Ran 54 tests` (was 48 before FPI-003; the 16F/2E are pre-existing data-dependent tests needing the populated dev DB — podman cannot start in this sandbox: `set sticky bit on /run/user/1000/libpod: read-only file system`). All 6 new regression tests pass: `BacktestHeldOutFold` ×2 + `ForecastCanFall` (clamp), `TestRunDailyGate` (ungated pairs), `TestForecastBlockFailClosed` (crop view), `TestDataHealth` (gap + alerts). Compose/CI YAML parsed and structure-asserted; `bash -n`/`py_compile` clean. Full findings/fix table, files, and pending items: `docs/market-intelligence/07-TICKET-FPI-003.md`. Summary of behaviour changes: forecasts can fall (clamp removed), serving and backtest use the same daily series (min modal price per mandi-day), pairs without a held-out backtest score are hidden and not forecast (`FPI_SERVE_UNGATED=1` to opt in), the gate reads `holdout_mape`, ingest outages and data gaps raise `job_alerts` rows surfaced at `/admin/health`, all compose services have `restart: unless-stopped`, the scheduler runs inside the API image at 06:30 IST, the dashboard is a container, secrets are env-interpolated, and `scripts/backup.sh` does nightly pg_dumps.

## 7. Known risks / open items

| # | Risk | Status |
|---|---|---|
| 1 | `/admin/*` endpoints have **no authentication** — anyone reachable can trigger ingest/forecast | **Closed 2026-11-20** — `X-Admin-Token` auth on all mutating `/admin/*` endpoints (PLAN §6); 401 on missing/invalid, 503 fail-closed when unconfigured. Tests 6/6 pass. |
| 2 | Dev DB password `cropfresh-dev-only` hardcoded in `docker-compose.yml` | **Partially closed 2026-11-25 (FPI-003)** — compose now interpolates `POSTGRES_PASSWORD`/`MINIO_ROOT_PASSWORD` from `.env`/environment (no credential values in the file; `.env.example` documents them). Values on this laptop are still dev-only; production needs Vault/secret store. |
| 3 | Redis and MLflow | Planned, not implemented (see 01-TECH-STACK.md) |
| 4 | 12% AMIC MAPE target met on 437/700 backtested series (62% served, avg 4.68%) | **Superseded 2026-11-25 (FPI-003)** — those were selection-fold numbers; real forecast-vs-actual error on the backfilled sample was 21.6% avg. Gate now requires held-out MAPE ≤ 12% (`holdout_mape`); re-run `scripts/backtest.py` on the real DB to repopulate, then publish the live MAPE after 2–4 weeks of `forecast_evaluations`. |
| 5 | Evaluation loop fix verified offline — first natural cron evaluation not yet observed | **Partially verified 2026-11-21** — `crontab -l` has the 06:30 IST entry, but the 2026-11-21 06:30 run never fired: the machine booted 08:20 IST (cron does not catch up missed runs) and `/tmp/fpi_daily.log` did not exist. Daily job run manually instead: `bash services/forecast/scripts/run_daily.sh` exit 0 — 204 arrivals stored, `pairs_forecast: 45` (horizon 7), 46 rows in `price_forecasts` for 2026-11-21, 16 recommendations logged, retention archived 371,430 rows to `price_forecasts_archive` (cutoff 2026-09-22, `dry_run: False` — first real archival). `evaluations_yesterday: 0` is correct: no run happened on 2026-11-20, so no 2026-11-20 forecasts existed to evaluate. A natural cron evaluation still needs the machine on at 06:30 IST two days in a row. |
| 6 | FPI-002 location-aware crop view | **DONE 2026-11-21** — Phases A–E complete. A–D as below (A: `GET /api/v1/geo/cascade` + 6 contract tests. B: per-horizon accuracy (`horizon_selection`, 236 pairs scored, avg MAPE 4.3/5.7/6.3% for 1-3/4-7/8-14 days), `FPI_HORIZON_DAYS` env (default 7, cap 30), `scripts/retention.py` archive job. C: `GET /api/v1/crop-view` (origin/distance/net-price ranking, backtest-only confidence labels, `gated` list, 25-entry cap). D: dashboard `/crop-view` page — `services/dashboard/app/crop-view/page.jsx` + `components/CropViewClient.jsx`; `npm run build` passes, route in build manifest; 6 API-side contract tests `services/forecast/tests/test_crop_view_dashboard.py`). **E (2026-11-21):** Playwright E2E `services/dashboard/e2e-crop-view.mjs` — 16/16 PASS at 390px and 1280px (cascade, state-mode net-price ranking, origin mode via Rayachoti APMC, forecast table with 90% CI, no page errors; screenshot `services/dashboard/e2e-crop-view-390.png`). Note: the e2e script selects `Rayachoti APMC`, not Madanapalli APMC — Madanapalli is not among Annamayya mandis in `/geo/cascade`. Error-shape reconciliation done: `04-API-CONTRACT.md` now documents the real FastAPI shapes (422 `{"detail":[...]}`, 404/503 `{"detail":"CODE: ..."}`), verified live. Ticket: `docs/market-intelligence/06-TICKET-FPI-002.md` — all phases complete. |
