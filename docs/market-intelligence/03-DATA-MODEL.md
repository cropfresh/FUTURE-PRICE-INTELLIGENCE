# FUTURE PRICE INTELLIGENCE — DATA MODEL

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** APPROVED - implemented (FPI-002 Phases A–B; FPI-003 held-out gate columns + `job_alerts`, see 07-TICKET-FPI-003.md; Phase 2 `features` schema, see 1.11)
**LAST UPDATED:** 2026-12-16
**STATUS EVIDENCE:** 2026-12-16 — §1 records the one-database/one-training-window data source rule; live psql: mandi_prices min arrival_date 2020-01-01, max 2026-12-16, 31,861,955 rows.
**STATUS EVIDENCE:** 2026-12-15 — `db/migrations/032_reconciliation_log.up.sql` applied on the dev cluster: `market_intel.reconciliation_log` exists (one row per `reconcile.report()` run; canonical count + per-store count/difference/`reconciled`), re-apply is a no-op (`IF NOT EXISTS`); see story 1.4.
**STATUS EVIDENCE:** 2026-12-05 — deployment-dump audit: the live `pgdata/` cluster (8,630,604 `mandi_prices` rows at dump time, max `2026-11-25`, plain PostgreSQL 18; the first daily ingest then brought it to 8,637,247 rows, max `2026-12-05` — PLAN §17) is public-only — no Phase 1 masters, no `features`/`backtests` schemas, no TimescaleDB extension. The cloud guide applies `009`–`012` and rebuilds Phase 1 after restore (guide §7.4); verified on the restored copy (8,238,442 aggregates). `012_forecast_accuracy.sql` adds the live-accuracy unique index and the `backtests.v_forecast_*` views (§1.4). Fresh-install migration fixed: `db/init/010_phase2_feature_pipeline.sql` now drops the v1 `features.dim_*` layout (created earlier in the same run by `008_feature_store.sql`) before creating v2, so `features.mandi_neighbours` references `public.mandi_master` (verified on a scratch PostgreSQL 18.7 cluster: all `db/init/*.sql` applied cleanly, `\d features.mandi_neighbours` shows `mandi_neighbours_mandi_id_fkey → mandi_master`; full suite `Ran 160 tests — OK`).
**STATUS EVIDENCE:** 2026-11-26 — `db/init/008_feature_store.sql` applied to the live dev DB (twice, idempotent); `features.price_features` is a Timescale hypertable; `tests/test_features.py` 20/20 OK incl. the leakage perturbation test; full suite 86 tests OK.
**STATUS EVIDENCE:** 2026-11-25 — `db/init/003_recommendation_quality.sql` defines `model_selection.holdout_mape` / `naive_mape`; `db/init/004_gate_holdout.sql` (idempotent ALTER) and `005_job_alerts.sql` applied to a clean Postgres 18 and verified by the FPI-003 tests (`tests/test_phase_b.py::TestDataHealth` etc.).

---

## 1. Tables (PostgreSQL + TimescaleDB)

**Data source rule (2026-12-16):** all tables are populated only from the permanent CropFresh database — `postgres://cropfresh@127.0.0.1:5433/market_intel` on the `pgdata/` cluster — which holds the full 2020–2026 archive (2020-01-01 to today; 31,861,955 `mandi_prices` rows, max `arrival_date` 2026-12-16). Never read from or train on any other database, seed, fixture or external source; training uses this database only.

### 1.1 `mandi_prices` (hypertable)
Historical + current reported mandi prices from data.gov.in.

| Column | Type | Notes |
|---|---|---|
| commodity | text | normalized commodity name |
| mandi | text | market name |
| state | text | |
| district | text | |
| variety | text | nullable |
| grade | text | nullable |
| arrival_date | date | the date the price was REPORTED — never shown as "live" |
| min_price | numeric | ₹/quintal |
| max_price | numeric | ₹/quintal |
| modal_price | numeric | ₹/quintal |
| source | text | default `data.gov.in` |
| ingested_at | timestamptz | |

Unique index: `(commodity, mandi, arrival_date)` — makes the daily sync idempotent.

### 1.2 `futures_prices`
Exchange-traded contract prices from NCDEX. These are market-traded contract prices, **not** predictions of what farmers receive at local APMCs — kept in a separate table to enforce that distinction.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| exchange | text | `NCDEX` |
| contract_expiry | date | expiry month of the futures contract |
| price | numeric | ₹/quintal (closing price) |
| trade_date | date | |
| source | text | `NCDEX-bhavcopy` |

Unique index: `(commodity, contract_expiry, trade_date)`.

### 1.3 `price_forecasts` (hypertable)
Output of the forecasting jobs.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| mandi | text | |
| forecast_for_date | date | the future date being predicted |
| horizon_days | int | 1..30 |
| forecast_price | numeric | ₹/quintal |
| ci_low / ci_high | numeric | confidence interval |
| model | text | `sarima` / `ets` / `lightgbm` / `angrau-amic` |
| model_version | text | |
| historical_accuracy | numeric | measured MAPE (MLflow), e.g. 0.865–0.964 |
| generated_at | timestamptz | |
| stale | boolean | true if generated_at is old / job failed |

Unique index: `(commodity, mandi, forecast_for_date, generated_at)`.

### 1.4 `forecast_evaluations`
Yesterday's forecast vs actual — closes the accuracy loop.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| mandi | text | |
| forecast_for_date | date | |
| forecast_price | numeric | |
| actual_price | numeric | daily aggregate the model was fitted on (mean modal, or arrival-weighted VWAP when `arrivals_tonnes` exists) — not a raw variety row |
| abs_error | numeric | `abs(actual_price - forecast_price)` |
| model | text | |
| horizon_days | int | horizon of the evaluated forecast (default 7; FPI-002 B1) |
| evaluated_at | timestamptz | |

Unique index: `(commodity, mandi, forecast_for_date, model, horizon_days)` —
`db/init/012_forecast_accuracy.sql`; re-running `evaluate_yesterday()` is
idempotent. The same migration adds the live-accuracy views in `backtests`:
`v_forecast_vs_actual` (forecast and actual side by side, with signed error,
absolute error and APE), `v_forecast_accuracy` (per commodity × model ×
horizon: n, MAE, MAPE, median APE), and `v_forecast_accuracy_by_commodity`
(per commodity: n, MAE, MAPE). `scripts/accuracy_report.py` prints the
30-day per-commodity table and `run_daily.sh` appends it to the daily log.

### 1.4a `horizon_selection` (FPI-002 B1)

Per-(commodity, mandi, horizon-bucket) walk-forward accuracy, written by `scripts/backtest_horizons.py`. Powers crop-view confidence labels for horizons beyond 7 days. Buckets: `1-3`, `4-7`, `8-14`. 15–30 days stays "not yet measured" by design.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| mandi | text | |
| horizon_bucket | text | `1-3` / `4-7` / `8-14` |
| best_model | text | lowest-MAPE model in the bucket |
| mape | numeric | bucket MAPE of best_model |
| per_model | jsonb | every model's bucket MAPE |
| folds | int | walk-forward folds used |
| n_obs | int | series length at test time |
| tested_at | timestamptz | |

Unique index: `(commodity, mandi, horizon_bucket)`.

### 1.4b `price_forecasts_archive` (FPI-002 B2)

Retention target for `price_forecasts` rows older than the keep-window (`scripts/retention.py`). Soft-delete: rows are moved here in one transaction, never bare-DELETEd; the API stops serving them once removed from `price_forecasts`. Same columns as `price_forecasts` minus the unique key, plus `archived_at timestamptz`.

### 1.5 `amic_bulletins` (metadata only; PDFs in object storage)

| Column | Type | Notes |
|---|---|---|
| bulletin_id | uuid | |
| s3_key | text | object storage path |
| published_period | text | e.g. `kharif-2026-pre-harvest` |
| crops_covered | text[] | max 11 AMIC crops |
| uploaded_by | text | |
| uploaded_at | timestamptz | |

### 1.6 `commodities`
Reference table of commodities seen in the feed (full coverage: KA/AP/TN).

| Column | Type | Notes |
|---|---|---|
| commodity | text | PK, normalized name |
| first_seen | date | default CURRENT_DATE |
| last_seen | date | default CURRENT_DATE |

### 1.7 `msp_prices`
MSP reference prices — CACP official 2025-26 kharif/rabi recommendations (₹/quintal).
Used by the best-price engine as a **floor reference**, not a market price. Source: cacp.gov.in.

| Column | Type | Notes |
|---|---|---|
| commodity | varchar(120) | part of PK |
| marketing_year | varchar(9) | part of PK, e.g. `2025-26` |
| msp_inr_qtl | numeric | |
| crop_season | varchar(10) | kharif / rabi / other |
| source | varchar(40) | default `cacp` |

### 1.8 `model_selection`
Winning model per (commodity, mandi) series, chosen by the backtest harness
(expanding-window CV, MAPE; backfilled by `services/forecast/scripts/backtest.py`).

| Column | Type | Notes |
|---|---|---|
| commodity / mandi | text | composite PK |
| best_model | text | |
| mape | numeric | **selection-fold** MAPE (used to pick `best_model`; optimistic by construction) |
| holdout_mape | numeric | FPI-003: chosen model's MAPE on the **held-out final fold** — this is what the 12% serving gate reads; NULL = untested |
| naive_mape | numeric | FPI-003: seasonal-naive MAPE on the same held-out fold (baseline) |
| per_model | jsonb | all tested models' scores |
| folds / n_obs | int | backtest setup |
| tested_at | timestamptz | |

### 1.10 `job_alerts` (FPI-003)
Failure/health rows written by the daily job, `scripts/alert.py` and the
data-health checks; surfaced at `GET /admin/health` → `recent_alerts`.

| Column | Type | Notes |
|---|---|---|
| id | bigint identity | PK |
| job | text | e.g. `daily_job`, `data_health`, `unit_test` |
| severity | text | `error` / `warning` |
| message / context | text / jsonb | human message + structured snapshot |
| created_at | timestamptz | indexed DESC |


### 1.9 `mandi_geo`
District-centroid coordinates per mandi, for transport-cost ranking.

| Column | Type | Notes |
|---|---|---|
| mandi | text | PK |
| state / district | text | |
| lat / lon | double precision | NOT NULL |
| matched_on | text | `district` or `state-fallback` |
| matched_at | timestamptz | |

### 1.10 `recommendation_log`
Daily snapshot of the ranked best-price recommendation, scored next day for hit-rate.

| Column | Type | Notes |
|---|---|---|
| id | bigint | identity PK |
| commodity | text | |
| as_of | date | |
| rank | int | |
| mandi | text | |
| rank_price | numeric | |
| payload | jsonb | full ranked response |
| logged_at | timestamptz | |

Unique on `(commodity, as_of, mandi)`; indexed on `(commodity, as_of)`.

### 1.11 `features` schema (Phase 3 feature store, v3)

Leakage-safe modelling features, built by `services/forecast/features/` (base DDL `db/init/010_phase2_feature_pipeline.sql`; v3 signals and run provenance added by `db/migrations/014_phase3_feature_signals.up.sql`, applied idempotently by `build.ensure_schema`; the v1 tables from `db/init/008_feature_store.sql` are superseded and dropped by 010's guarded migration on databases that still have them). Contract: a feature row for `price_date = T` reads only source rows with `arrival_date <= T - 1` (`AS_OF_LAG = 1` in `features/spec.py`); trailing windows only; rows generated only on observed price dates.

| Table | Grain | Notes |
|---|---|---|
| `features.crop_calendar` | commodity × state (NULL = national) | sowing / harvest / marketing / **peak** month arrays; published in advance, so calendar features cannot leak |
| `features.festival_calendar` | date × festival × scope | national + state-specific, 2020–2027 |
| `features.mandi_neighbours` | mandi × neighbour | k=5 nearest within 150 km, geometry-derived |
| `features.price_features` | commodity+state+district+mandi+`price_date` (hypertable) | 109 feature columns: price history (lags 1/2/3/7/14/21/30/90/365d, trailing mean/median/std/min/max/obs counts, pct-changes 1–30d, momentum, observation density), state-pooled rolls + returns, seasonality (calendar, annual + semi-annual Fourier, day-of-week dummies, sowing/harvest/marketing/peak flags, festival distance and 7-day lead/lag), dormant arrivals/weather, neighbour pools, market structure |
| `features.feature_metadata` | one row per feature | written from `features/spec.py`; null policy + latest allowed input; `last_run_id` stamps the build that wrote it |
| `features.feature_runs` | one row per build | scope `params`, `feature_version`, `date_start`/`date_end`, `rows_written`, `duplicates_skipped`, `chunk_count`, and the per-column `missingness` summary (`jsonb`) |

Duplicates (same commodity+mandi+date) are resolved at read time — latest `ingested_at`, then max `modal_price` — and counted in `features.feature_runs.duplicates_skipped`; the base table is never modified.

### 1.12 Phase 2 name canonicalization, hygiene and gap ledger (`db/migrations/017_*`)

Canonical names are enforced on write and auditable afterwards: one spelling per commodity and per state, price outliers flagged (never deleted), arrivals never stored as 0, and calendar holes classified by the ingestion evidence that covers them.

| Table | Grain | Notes |
|---|---|---|
| `public.state_alias` | raw state string | `state_name` canonical + `match_rule` (`exact`/`normalized`/`manual`/`test_data`/`unmapped`); `unmapped` is a data-quality failure, `test_data` keeps known junk values out of the real states |
| `public.commodity_alias` (extended) | raw commodity string | + `norm_key` (indexed) and `match_rule`; `commodity_master.canonical_name` is generated from `commodity_name` |
| `public.location_alias` | state × district/market spelling | documents the spelling variants and their canonical form; **not** applied on write (Phase 1 keeps same-name mandis in different districts distinct) |
| `public.mandi_geo_link` | state × district × market | `matched` + `match_method` (`exact`/`normalized`/`unmatched_geo_state`/`unmatched_geo_mandi`) + lat/lon; every triple has a row, so an unmatched mandi is queried, not inferred |
| `market_intel.price_quarantine` | one row per (price row, reason) | reasons: `non_positive_price`, `min_gt_max`, `modal_outside_range`, `price_spike` (robust z > 6 against the series median/MAD) |
| `market_intel.v_mandi_prices_clean` | view | `modal_price > 0`, `min <= max`, spike-flagged rows excluded; the read surface for features |
| `market_intel.arrival_availability` | series (commodity × state × district × market) | `observed_days`, `arrivals_days`, `arrivals_coverage_pct`, `has_arrivals` |
| `market_intel.calendar_gaps` | series × contiguous missing range | `gap_class` = `upstream_gap` (the pipeline asked; the source had nothing) or `ingest_gap` (no ingestion record covers the day), plus `evidence` and `feed_days_covered` |
| `market_intel.v_feed_coverage` | day | days covered by a successful run (`daily_import_log`, `daily_import_state`) or a completed year backfill (`backfill_*_state`); the classifier for the gap ledger |
| `market_intel.name_rewrite_log` | rewritten row × column | pre-image of every 017 rewrite; `017_*.down.sql` restores from it |
| `market_intel.name_quarantine` | unseen (kind, raw name) | the write trigger registers variants it cannot map instead of renaming them silently |
| `market_intel.hygiene_runs` | one row per build | step, status, counts (lineage for `scripts/phase2_build.py`) |
| `market_intel.reconciliation_log` | one row per `reconcile.report()` run | canonical row count + per-store `{rows, canonical_rows, difference, reconciled}` for the dq-mart, the aggregate store and the gap ledger; `all_reconciled`; read by `/admin/health` as `reconciliation` and written by the daily job (story 1.4, `032_reconciliation_log`) |

Write path: `market_intel.trg_fpi_normalize_prices` (BEFORE INSERT OR UPDATE on `market_intel.mandi_prices`) maps `commodity_name`/`state_name` through `public.fpi_canonical_commodity`/`fpi_canonical_state`, turns `arrivals_tonnes` 0 into NULL, and registers unseen spellings. A CHECK constraint (`ck_mandi_prices_arrivals_positive`) keeps `arrivals_tonnes` NULL or positive. `scripts/daily_collect.py` and `app/ingestion/datagov.py` apply the same rules in Python (`app/phase1/normalize.py`), loading the alias map once per run.

## 2. Redis keys


| Key | TTL | Content |
|---|---|---|
| `prices:latest:{commodity}:{mandi}` | 1h | latest reported price JSON |
| `forecasts:{commodity}:{mandi}` | 6h | forecast series JSON (≤30 days) |
| `futures:strip:{commodity}` | 12h | futures by expiry |

## 3. Price category mapping (from module spec)

| Category | Source of rows | Table |
|---|---|---|
| Historical Price | data.gov.in (past arrival_dates) | `mandi_prices` |
| Current Price | data.gov.in (latest arrival_date) | `mandi_prices` |
| Forecast Price | own models (statsmodels/LightGBM) or verified provider (ANGRAU AMIC) | `price_forecasts` |

Commodity futures (NCDEX) are a **fourth, separate view** — contract prices, not farmer mandi prices — stored in `futures_prices`.
