# Brief — FPI multi-horizon redesign (source, as received 2026-12-14)

**STATUS:** source input — not a product artifact; quoted for provenance and re-read on update.
**LAST UPDATED:** 2026-12-14
**STATUS EVIDENCE:** 2026-12-14 — pasted by the user into the chat that created this initiative; reproduced without change below.

---

Redesign and implement the Future Price Intelligence (FPI) platform into an end-to-end,
multi-horizon (7 to 180 days / up to 6 months), multi-model forecasting architecture with
full entity modeling, seasonal & weather/exogenous signals, and upgraded API endpoints.

Target Environment & Hard Constraints:
- Database: PostgreSQL 18.7 (`127.0.0.1:5433/market_intel`, `plpgsql` only — no TimescaleDB).
- Business Key Invariant: `(state_name, district_name, market_name, arrival_date, commodity_name, variety, grade)`.
- Arrivals Hygiene: Keep unpopulated `arrivals_tonnes` as `NULL` — NEVER coerce missing arrivals to `0`.
- Advisory Framing: All forecasts, intervals, and seasonal insights are strictly advisory-only (never trading/financial guarantees).
- Leakage Rule: Every feature, weather signal, seasonal indicator, and exogenous value used for an origin date `T` must be strictly available on or before `T`. Zero future leakage (`feature_date > origin_date` is forbidden).
- Execution Discipline: Set session-level `statement_timeout`; scope `work_mem='1GB'` and `enable_nestloop=off` only to heavy 28M-row analytical/build steps; commit per logical step; leave zero `ZZTest*` / `ZZFeatureDistrict*` debris or orphaned background processes; never hardcode or print secrets.

Execute the redesign in 6 sequential, verified phases:

## PHASE A — Data Repair, Live Error Audit & Ingestion Continuity (FIRST)
1. Live Evaluation & Error Audit (`P0`):
   - Inspect live forecast evaluation rows (currently showing ~18.70% MAPE vs. 4.73%–9.62% backtest buckets, with `pct_error` and `direction_correct` `NULL`).
   - Fix evaluation computation and backfill `pct_error`, `direction_correct`, signed bias, and per-horizon error buckets; write a reproducible diagnostic script explaining the exact root cause of live vs. backtest divergence.
2. Schema Hygiene, Duplicates, Aliases & Continuity (`P1`):
   - Apply pending K2 migrations (`019–022` for duplicate keys, alias groups, and un-aliased spellings) cleanly, preserving intentional multi-source `source_file` provenance where appropriate and accounting for states lacking `mandi_geo` coordinates.
   - Audit and repair the `2026-04-22` to `2026-11-25` hole from `data.gov.in` archive sources where available, classify verified upstream gaps in `known_upstream_gaps`, and rebuild `commodity_mandi_data_quality`, `calendar_gaps`, and Phase 1/2 aggregates so counts match `market_intel.mandi_prices` exactly.
   - Add a continuity SLI tracking top-200 series with >=24 of the last 26 months of coverage, and promote reusable analysis scripts into `services/forecast/lab/`.
3. Production Ingestion Readiness:
   - Verify why `/api/v1/accuracy/summary` showed stale `last_successful_ingestion` / `evaluated_forecasts = 0`, ensure API read paths use canonical `market_intel.mandi_prices` (28.34M+ rows) rather than legacy `public.mandi_prices`, and verify scheduler/alert wiring without exposing secrets.

## PHASE B — Entity Hierarchy, Seasonality, Weather & Exogenous Store
1. Multi-Entity Normalization & Dimension Linkage:
   - Structure clean entity relationships across Product (`commodity_group` / storability class -> `commodity` -> `variety` -> `grade`) and Geography (`state` -> `district` -> `mandi` -> `mandi_geo` lat/lon/elevation).
   - Tag commodities by horizon eligibility / storability profile (e.g., storable cereals/pulses/oilseeds/tree fruits eligible up to 180 days vs. high-volatility perishables/spices capped at shorter horizons).
2. Leakage-Safe Calendar & Agricultural Seasonality Features:
   - Build deterministic calendar & crop-cycle signals anchored strictly on `origin_date`: month, week-of-year, day-of-week, cyclical `sin/cos` harmonics, Indian crop seasons (`Kharif`, `Rabi`, `Zaid`), regional sowing/harvest windows, festival demand flags, and data-completeness/gap-age indicators (plus `arrival_is_present` flags without turning `NULL` arrivals into `0`).
3. Weather & Policy/Market Exogenous Signals:
   - Expand exogenous tables beyond single-date snapshots into time-indexed series:
     * `msp_prices`: time-indexed Minimum Support Price floor/ratio features aligned to effective marketing seasons.
     * Weather/climate signals (IMD/gridded district or state rainfall, cumulative seasonal/monsoon rainfall anomaly, temperature min/max/anomaly) aligned strictly up to `origin_date`.
     * Futures/forward curve features where available, with graceful `NULL`/missingness indicators when absent.

## PHASE C — Multi-Model, Multi-Horizon Forecasting Engine (Up to 6 Months)
1. Direct Multi-Horizon Architecture (7d, 14d, 30d, 60d, 90d, 120d, 180d):
   - Use direct horizon-specific models (never 180-step recursive daily rollouts) combining daily-origin features for short horizons (7d–30d) with commodity x state/district monthly/weekly panel features for medium/long horizons (60d–180d).
2. Multi-Model Portfolio & Quantile Intervals:
   - Implement and benchmark multiple model families on identical walk-forward out-of-time splits:
     * **Baselines:** `Naive` (last observed) and `Seasonal Naive` (same period prior year).
     * **LightGBM:** Pooled tabular regressor + quantile heads (`P10`, `P50`, `P90`).
     * **XGBoost:** Pooled tabular regressor + quantile/interval heads (`P10`, `P50`, `P90`) capturing non-linear lag/weather/MSP interactions.
     * **CatBoost:** Symmetric-tree model leveraging high-cardinality entity categoricals (`commodity`, `variety`, `grade`, `state`, `district`, `mandi`).
     * **Regularized Linear / Ridge Ensemble:** Stabilizer for low-depth or noisy series + weighted/stacked blend where validated.
3. Hierarchical Reconciliation & Per-Entity Champion Selection:
   - Reconcile predictions across `commodity -> state -> district/mandi` so state/commodity seasonal structure stabilizes noisy mandis.
   - Select the winning champion per `(entity, horizon)` strictly on out-of-time walk-forward validation (retaining `Naive` or `Seasonal Naive` whenever ML models do not beat the baseline).

## PHASE D — Horizon Policy, Calibrated Gates & Spec Update
1. Replace the single flat 12% gate and 30-day cap with calibrated horizon & crop-class policy:
   - Update `AGENTS.md` §6, `services/forecast/app/config.py` (`FPI_HORIZON_DAYS` up to `180`), `services/forecast/scripts/backtest_horizons.py`, and `services/forecast/tests/test_phase_b.py` deliberately as a documented spec upgrade.
   - Enforce horizon-specific accuracy floors (e.g., <=10% at 7d, <=12% at 30d, <=15% at 90d, <=18% at 180d for eligible storable classes, plus beating naive baseline) and explicitly refuse/gate >30d forecasts for high-volatility perishables where historical error exceeds safe advisory thresholds.

## PHASE E — Upgraded FastAPI Backend & Dashboard Contract
1. Improve API Endpoints (`services/forecast`):
   - Keep `/healthz` (fast process check) and `/readyz` (DB check) fast; make `/admin/health` report ingestion freshness, gap counts, model/exogenous freshness, and evaluation status cleanly without timing out.
   - Upgrade forecast endpoints to accept horizons across `7, 14, 30, 60, 90, 120, 180` days and return structured responses:
     * `status`: `"supported" | "unsupported_horizon_for_crop" | "insufficient_history"`
     * `point_forecast` (`p50`), `interval` (`p10`, `p90`), `champion_model` (`lightgbm` / `xgboost` / `catboost` / `ensemble` / `seasonal_naive` / `naive`), `horizon_days`, `data_as_of`, `exogenous_coverage`, and explicit `advisory_disclaimer`.
   - Upgrade `/api/v1/commodities`, `/api/v1/accuracy/summary` (broken down by horizon, model family, and crop class with MAPE, MAE, bias, directional accuracy, and baseline lift), and add/expose seasonal + weather context endpoints for entity drill-downs.
2. Update Dashboard (`services/dashboard`) if present in repo:
   - Support horizon selector chips (`7d`, `30d`, `3m`, `6m`), render `P10–P90` uncertainty bands, display clear unavailable/advisory messaging for perishables beyond 30 days, and show per-horizon accuracy cards.

## PHASE F — Verification, Benchmarks & Closeout Report
1. Run unit, leakage, API contract, and walk-forward backtest verification tests across all phases.
2. Confirm zero `ZZTest*` rows in PostgreSQL, clean git status on non-target files, and verify HTTP 200 + latency on `/healthz`, `/readyz`, `/api/v1/commodities`, `/api/v1/accuracy/summary`, and multi-horizon forecast endpoints.
3. Produce a final summary table showing:
   - Cleaned dataset & exogenous row counts
   - Walk-forward benchmark comparison (`Naive` vs `Seasonal Naive` vs `LightGBM` vs `XGBoost` vs `CatBoost` vs `Ensemble`) across `7d, 30d, 90d, 180d`
   - Verified API endpoints and remaining operational items.
