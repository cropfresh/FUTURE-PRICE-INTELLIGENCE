# Phase 0 — Audit of the FPI forecasting system

**STATUS:** PROPOSED (audit report + implementation plan; no code or data changed in this phase)
**LAST UPDATED:** 2026-11-26
**STATUS EVIDENCE:** 2026-11-26 — read-only psql probes against the permanent DB (`127.0.0.1:5433/market_intel`) and the test suite `cd services/forecast && .venv/bin/python -m unittest discover -s tests -t .` → `Ran 66 tests in 16.786s — OK`. All numbers in this report come from those probes or from file reads of the paths cited. No application code was modified and no DML/DDL was run.

Note on location: this report lives at `docs/forecasting/PHASE_0_AUDIT.md` as named by the Phase 0 task. The existing forecasting docs live in `docs/forecast/` and the module specs in `docs/market-intelligence/`; the phase plan below does not supersede any of them.

---

## 1. Current system architecture

- **Forecast API:** Python/FastAPI, `services/forecast/app/main.py` (555 lines) — single app, routers/modules: `market.py`, `crop_view.py`, `recommend.py`, `amic.py`, health/admin in `main.py`; forecast logic in `app/forecasting/engine.py` (348 lines) and `app/forecasting/series.py`.
- **Dashboard:** Next.js 15 (App Router, JS) in `services/dashboard/`.
- **Database:** PostgreSQL 18 + TimescaleDB, permanent cluster started by `scripts/start_postgres.sh` from `pgdata/`, **port 5433**, db `market_intel`, user `cropfresh`. The live schema is `public` (verified: `information_schema.schemata` has **no** `market_intel` schema).
- **Containers:** `docker-compose.yml` (db, redis, minio→`docker.io/pgsty/silo`, api, scheduler, dashboard) under Podman. The compose `scheduler` (06:30 IST) still exists for a deployed stack, but on this laptop the operative ingest path is the **manual `scripts/daily_collect.sh`** (PLAN.md §1: "the laptop is often off at 06:30").
- **Ingestion:** `services/forecast/app/ingestion/` (`datagov.py`, `run.py`, `ncdex.py`) + root pipeline `scripts/daily_collect.py`/`.sh` (data.gov.in rolling feed + yearly parquet archive), state checkpoints in `daily_import_state`.

## 2. Current forecast flow

1. **Ingest** arrivals into `mandi_prices` (daily feed; idempotent upserts) and NCDEX futures into `futures_prices`.
2. **Backtest** each `(commodity, mandi)` pair with an expanding-window walk-forward (`services/forecast/scripts/backtest.py`, horizons in `backtest_horizons.py`) and store the winning model in `model_selection(best_model, holdout_mape)`.
3. **Gate:** pairs with `holdout_mape > 0.12` are not served (AGENTS.md rule + PLAN.md §4 superseded note).
4. **Daily forecast:** `scripts/daily_job.py` → `engine.run_daily()` forecasts the **top ~300 pairs by recent arrivals** (`daily_job.py:79` `--pairs` default `300`) into `price_forecasts` (horizon 7 by default, `FPI_HORIZON_DAYS` clamped 1–30).
5. **Evaluate:** next day `scripts/evaluate_live.py` joins forecasts to realised prices and writes `forecast_actuals`; `evaluate_yesterday` writes `forecast_evaluations`.
6. **Recommendations** logged to `recommendation_log`; retention archives old forecasts to `price_forecasts_archive`.

Model dispatch (`engine.py:130-140`) selects per pair among `holt_winters`, `seasonal_naive`, `moving_avg`, `ensemble`, `lightgbm`. LightGBM is a real implementation (`engine.py:69-91`, guarded `import lightgbm`, `n_estimators=300, learning_rate=0.05, num_leaves=31`), not a stub — an earlier audit note claiming a `NotImplementedError` hook is wrong as of 2026-11-26.

**Granularity:** every forecast is per-`(commodity, mandi)`. There is **no state dimension** in the features (state only rides along as a column), **no pooling** across mandis of the same commodity, **no commodity taxonomy** (variety/group classes), and seasonality is **weekly only** (`WEEKLY_SEASONAL = 7` in `engine.py`) — no annual/monthly crop-cycle terms, no weather, crop-calendar or festival features.

## 3. Current database schema

Live tables in `public` (verified 2026-11-26): `mandi_prices` (hypertable), `mandi_geo` (state/mandi + lat/lon), `msp_prices`, `futures_prices`, `price_forecasts`, `price_forecasts_archive`, `forecast_actuals`, `forecast_evaluations`, `horizon_selection`, `model_selection`, `model_registry`, `job_alerts` (cols: `job, severity, message, context, created_at`), `recommendation_log`, `daily_import_state`. Schema DDL: `db/init/001_schema.sql` + migrations `004`–`007`.

- `mandi_prices`: 4,262,290 rows, `arrival_date` 2023-01-01 → 2026-11-26; unique index `uq_mandi_prices (commodity, mandi, arrival_date, variety, grade)`; other indexes: `ix_mandi_prices_state_date`, `mandi_prices_arrival_date_idx`. **No commodity-leading index** for commodity-wide analytics.
- `mandi_geo` covers most states but **7 state spellings in `mandi_prices` do not join**: `Andaman and Nicobar, Arunachal Pradesh, Chattisgarh, Jammu and Kashmir, Keralam, NCT of Delhi, Uttrakhand` (probe: `LEFT JOIN mandi_geo … IS NULL`).
- `model_selection`: 904 scored pairs, 389 pass the ≤0.12 gate (probe 2026-11-26).
- `forecast_actuals`: 20 rows, max `forecast_for_date` 2026-11-26, 2 duplicate `(commodity, mandi, forecast_for_date, horizon_days)` keys — live monitoring just restarted and is not dedupe-protected.

**Important data-location finding.** PLAN.md §2b records a full 2020–2026 archive (28,205,025 rows; 2024 = 5,527,169) loaded on 2026-11-25 into `market_intel.mandi_prices` — the retired tmp-era `market_intel`-schema layout (`commodity_name`/`market_name` columns). The permanent DB **no longer has that schema** (0 rows in `information_schema.schemata`; `to_regclass('market_intel.forecast_actuals')` is NULL). The full-year archive survives only in the 2026-11-25 backups: `backups/market_intel_20261125_160012.dump` and `..._162619.dump` (963 MB custom dumps; TOC shows `SCHEMA - market_intel cropfresh` with `mandi_prices`, `crop_seasons`, `daily_import_log`) and `backups/fpi-db-20261125-164022.sql.gz`. The live `public.mandi_prices` hypertable never contained 2020–2022/2024 — it holds the ingest-produced span only.

## 4. Current API endpoints (services/forecast/app/main.py)

- `GET /api/v1/commodities`, `GET /api/v1/market/rates-nearby`, `GET /api/v1/market/forecast` (FPI-004)
- `GET /api/v1/crop-view`, `GET /api/v1/geo/cascade` (FPI-002)
- `GET /api/v1/best-price`, `GET /api/v1/recommendations/hit-rate`
- `GET /api/v1/accuracy/{commodity}` (per-mandi MAPE, 30-day window) and `GET /api/v1/accuracy/summary` (**broken**, see §6)
- `GET /api/v1/forecasts`, AMIC bulletin endpoints (`/api/v1/amic/*`)
- `GET /admin/health` (public, aggregates), mutating `POST /admin/*` behind `X-Admin-Token` (401 missing/invalid, 503 fail-closed when unset)

## 5. Current frontend pages (services/dashboard)

- `/` home, `/forecast` (location-aware market forecast, FPI-004), `/futures` (NCDEX), `/accuracy` (`components/AccuracySummaryPanel.jsx`), `/crop-view` (`components/CropViewClient.jsx`), `/best-price`.
- The `/accuracy` page renders whatever `/api/v1/accuracy/summary` returns; with the endpoint erroring, the panel has no live data.

## 6. Current accuracy methodology

- **Backtest layer is genuinely walk-forward:** expanding-window folds, the most recent fold held out, seasonal-naive baseline, and the serving gate reads held-out `holdout_mape` (FPI-003 fix; PLAN.md §4 superseded note documents that the old 437/700 @ 4.68% figures were optimistic selection-fold scores).
- **Live accuracy is nearly empty:** `forecast_actuals` has 20 rows (max 2026-11-26) — monitoring restarted today after the migrations; 2–4 weeks of continuous daily runs are needed before live MAPE means anything.
- **`GET /api/v1/accuracy/summary` is broken.** `main.py:262-267` and `main.py:278-280` query the retired schema:

```sql
SELECT count(*), avg(abs_pct_error), ...
FROM market_intel.forecast_actuals          -- main.py:267
...
SELECT max(finished_at) FROM market_intel.daily_import_log
WHERE status = 'ok'                          -- main.py:279-280
```

  Verified: no `market_intel` schema exists (`SELECT schema_name FROM information_schema.schemata WHERE schema_name='market_intel'` → 0 rows). No test covers this route (`grep accuracy/summary services/forecast/tests` → no matches). Every other reference was de-qualified in the 2026-11-26 fix pass; these two were missed.

## 7. Data-quality risks

1. **History gap in the live DB.** Monthly counts show 2023 (small sample, ~3.5k/month), then 2025-01 → 2026-04, then 2026-11 only. **All of 2024 and 2026-05→2026-10 are absent**; 2025-11 (20,671) and 2026-11 are partial. Any model needing annual seasonality trains on at most ~16 usable months.
2. **Full archive sits in backups, not the live DB** (§3) — 2020–2026 including 2024 can be restored from `backups/market_intel_20261125_*.dump`, or re-loaded by re-running the per-year parquet loader `scripts/backfill_market_intel.py` into the `public` layout.
3. **Upstream-impossible dates:** 244 dates since 2025-11-07 (22 in 2025, 222 in 2026) are absent from both data.gov.in sources (PLAN.md §1) — these cannot be backfilled from the current feed; an alternative source (e.g. Agmarknet reports) would be needed.
4. **Commodity-name variants.** 386 distinct commodity strings. Live example (probe 2026-11-26): canonical `Ragi (Finger Millet)` = 1,490 rows; variant `Ragi(Finger Millet)` = 2 rows with `arrival_date` 2026-11-19 — variants are **still landing after** the canonicalisation pass, so the fix must be a DB constraint/trigger, not a one-time merge.
5. **State-alias spellings** (7 states, §3) break any state-aware grouping or join to `mandi_geo` coordinates.
6. **`forecast_actuals` duplicates** (2/20 rows) — no unique key; with `ON CONFLICT` absent, reruns will double-count accuracy rows.
7. `job_alerts` currently has a single `data_health` warning in the last 2 days (the hundreds of spelling-split alerts seen during earlier probes were from the retired layout and did not survive the cleanup).

## 8. Leakage risks

1. **Live evaluation join has no time-of-forecast guard.** `scripts/evaluate_live.py:31-46` joins `price_forecasts` to realised prices on `(commodity, mandi, forecast_for_date)` with **no** `generated_at < forecast_for_date` condition — a forecast regenerated after the fact would score as if made in advance. (The `LEFT JOIN forecast_actuals … WHERE fa.id IS NULL` clause is an idempotency guard, not a leakage guard.)
2. **Backtest folds walk row positions, not calendar dates** (`scripts/backtest.py`): on gappy series (this DB) a "horizon-N" fold can actually span a much longer calendar gap, mislabelling horizon accuracy.
3. **Confidence intervals use in-sample residual σ** (`engine.py` forecast block) — understates true uncertainty; the held-out σ from `model_selection` should be used instead.

## 9. Missing features and data sources

- **Arrivals quantity** (`arrivals_tonnes`) is runtime-detected and mostly absent from the API span — needed for demand/supply signals.
- **Weather** — no table; `mandi_geo` lat/lon is ready as the join key.
- **Crop calendar** — no live table (a `market_intel.crop_seasons` table exists only inside the retired-schema dumps).
- **Festival/harvest calendar, state-level market info** — no tables.
- **Commodity taxonomy** (group/variety/seasonality class) and canonical-name mapping — not modelled; alias merging is a script, not a constraint.
- **State dimension in models, annual seasonality terms, cross-mandi pooling, model-registry promotion flow** (`model_registry` exists but the pipeline writes only `model_selection`).

## 10. Proposed target architecture

1. **Restore the history**: load the 2020–2026 archive into `public.mandi_prices` (restore from `backups/market_intel_20261125_*.dump` mapping `commodity_name→commodity`, `market_name→mandi`, …, or re-run `scripts/backfill_market_intel.py` pointed at the public layout) → ~28M rows, continuous 2020→now except upstream-impossible dates.
2. **Reference/alias layer**: `commodity_alias(variant → canonical)` enforced at ingest (trigger/CHECK), `state_alias` fixing the 7 spellings; `commodity_taxonomy` (group, variety, annual-seasonality class, crop-calendar months).
3. **Feature store**: per-pair series + annual Fourier terms (sin/cos of day-of-year), crop-calendar & festival flags, arrivals, weather (via `mandi_geo`), all computed at `(commodity, mandi, date)` grain.
4. **Modelling ladder with pooling**: per-mandi model (today) → pooled **commodity × state** model → pooled global commodity model; choose the level by held-out MAPE per pair; LightGBM (already implemented) as the pooled learner, statistical models as baselines; promote via `model_registry`.
5. **Honest evaluation**: calendar-date walk-forward folds; true-horizon labels; `generated_at < forecast_for_date` guard in live evaluation; unique key + dedupe on `forecast_actuals`; per-commodity and per-state accuracy rollups feeding `/accuracy` and the crop view.
6. **Serving & performance**: commodity-leading index (`(commodity, arrival_date)`) or Timescale continuous aggregates (monthly rollup per commodity/state) so commodity-wide dashboards stop scanning chunks; payloads stay ≤30-day horizon JSON (AGENTS rule 6).

## 11. Proposed phase-by-phase implementation plan

**Phase 1 — Data repair & job hygiene (no model changes).**
- Restore the 2020–2026 archive into `public.mandi_prices`; verify per-year counts vs PLAN.md §2b (2024 = 5,527,169 etc.).
- `commodity_alias` + ingest-time canonicalisation + constraint; fix the 151+ late-landing variants (Ragi evidence §7.4).
- `state_alias` mapping (7 states) applied to `mandi_prices.state` / joins.
- Fix `/api/v1/accuracy/summary` (`main.py:267,279` → `forecast_actuals` / `daily_import_log` in `public`); add a route test.
- Unique key on `forecast_actuals`; leakage guard in `evaluate_live.py`.
- Re-run `scripts/backtest.py` over the restored history; refresh `model_selection`/`horizon_selection`.
- Acceptance: suite green; `/accuracy/summary` returns live + backtest numbers; `SELECT count(*) FROM mandi_prices` ≈ 28M; zero commodity strings outside the canonical set after ingest.

**Phase 2 — Evaluation hardening.** Calendar-date folds in `backtest.py`; held-out σ for CIs; per-commodity/per-state accuracy reports (new `accuracy_rollup` or SQL views); acceptance: horizon MAPE monotone with horizon; no fold mixes pre/post dates.

**Phase 3 — Seasonality & external features.** `commodity_taxonomy` + `crop_seasons` + festival calendar tables; annual Fourier features; ingest arrivals + weather (via `mandi_geo` lat/lon); acceptance: annual-seasonality models beat weekly-only baseline on held-out folds for seasonal commodities (onion, tomato, potato).

**Phase 4 — Commodity-specific models at scale.** LightGBM with pooling ladder over all gate-passing pairs; `model_registry` promotion with per-commodity gate; acceptance: pooled model ≥ per-mandi baseline on held-out MAPE for ≥60% of pairs per commodity.

**Phase 5 — Serving & performance.** Commodity-leading index / continuous aggregates; state-aware crop view & `/market/forecast` blending; load test commodity-wide endpoints (<1s).

**Phase 6 — Dashboard & AMIC.** Per-commodity/state accuracy pages; AMIC bulletins consuming the new models; EN+regional labels per existing convention.

## 12. Open questions

1. **Archive restore path** — restore from the 2026-11-25 dumps (fastest, but the dump also carries the retired `market_intel` schema; restore must be schema-mapped) vs re-run `scripts/backfill_market_intel.py` from source parquets. Decision needed before Phase 1.
2. **The 244 upstream-impossible dates** (PLAN.md §1) — accept the gap or source an alternative provider for those windows?
3. **Scheduler on this laptop** — the manual `scripts/daily_collect.sh` path requires the machine on and a human; is a deployed compose host planned so the 06:30 IST scheduler becomes real? Live accuracy (Phase 2+) needs uninterrupted daily runs.
4. **Legacy layout artifacts** — `scripts/sql/*` and the dump-resident `market_intel` schema (`crop_seasons`, `daily_import_log`): deploy them into `public` (crop calendar is needed in Phase 3) or archive as superseded?
5. **Scope of "state-aware"** — state as a pooling level (Phase 4 ladder) vs state as a serving filter only? Phase 4 assumes both.

## 13. Risks and assumptions

- **Assumed:** the permanent DB is `127.0.0.1:5433/market_intel` (per PLAN.md and `scripts/start_postgres.sh:8`); the 6 working-tree files modified by the user on 2026-11-26 (`PLAN.md`, `04-API-CONTRACT.md`, `crop_view.py`, `test_crop_view.py`, `CropViewClient.jsx`, `next.config.mjs`) are newer work and were not reverted or altered.
- **Risk:** forecast accuracy claims from before 2026-11-25 are selection-fold-optimistic; all Phase 2+ acceptance criteria above use held-out numbers only.
- **Risk:** model behaviour trained on the current 16-month span may shift after the 28M-row restore; re-run backtests before promoting any model.
- **Constraint:** pricing stays advisory-only, stale data flagged, 30-day JSON cap, farmer-facing pages render on low-end phones (AGENTS.md §6) — every phase above is bound by these.
- **Constraint honoured in Phase 0:** no application code changed, no DML/DDL run; all probes were `SELECT`-only.
