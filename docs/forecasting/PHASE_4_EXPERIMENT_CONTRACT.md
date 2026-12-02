# Phase 4 — Experiment Contract (Future Price Intelligence)

**STATUS:** PROPOSED (awaiting user approval — Phase 4 implementation starts only after this contract is approved **and** the Phase 2 close-out + Phase 3 `--commit` backtest succeed)
**LAST UPDATED:** 2026-11-26
**STATUS EVIDENCE:** 2026-11-26 16:35 IST — read-only probes on the dev DB (`127.0.0.1:5433/market_intel`): `features.feature_metadata` returned 87 rows, all `feature_version='v2'`; `commodity_master` ids 795/844/780/866; `state_master` KA=121; per-quintal price medians from `public.daily_mandi_price_aggregates` (values in §4). All protocol constants cross-checked against `services/forecast/baselines/backtest.py`.

This document freezes every knob of the Phase 4 experiment **before** any model code is
written. Changes after approval require a new dated section in this file, never silent edits.

---

## 1. Scope

- **Commodity IDs (frozen):** Ragi (Finger Millet) `795` · Tomato `844` · Onion `780` · Beans `866`.
  Beans is `866`; French Beans `1064` is out of scope.
- **State (frozen):** Karnataka, `state_id = 121`.
- **Modelling unit:** commodity + state (minimum) with the sparse-mandi hierarchy of §7;
  mandi-level detail where data quality allows.
- **Target:** daily modal mandi price (₹ per quintal), from the Phase 2 feature store
  (`features.price_features`, `feature_version='v2'`).
- **One model set per commodity-state pair.** No global cross-commodity model is ever trained.

## 2. Backtest protocol (Phase 3-compatible, frozen)

Identical to Phase 3 (`services/forecast/baselines/backtest.py:28-33`):

| Constant | Value |
|---|---|
| Horizons | 1, 7, 14, 30 days |
| Origin spacing | 30 days |
| Max origins | 12 (rolling-origin walk-forward, anchored at series first observation) |
| Origin eligibility | ≥ 30 obs total at/before origin AND ≥ 10 obs in the prior 90 days |
| Approval minimum points | n ≥ 30 per (pair, horizon) on shared points |

- **Exact-date actuals protocol (frozen):** a scored point exists only when an actual price is
  observed on the exact target date (origin + h). Actuals are never forward-filled or interpolated.
- **Paired fairness (frozen):** every model is scored on the same point set per (pair, horizon);
  a point where any compared model lacks a prediction is dropped for all models.
- **Origins for Phase 4** are computed by the same `eligible_origins()` on the same pooled
  state-grain series builder Phase 3 used, so origin dates are identical to the Phase 3 run.
- **Direct per-horizon models (frozen):** features are read at the issue (origin) date; the
  training target is the exact price at `t + h` with `t + h ≤ origin`. Four horizons × three
  quantiles = 12 LightGBM fits per pair. **No recursive forecasting.**

## 3. Feature list (frozen)

The store holds 87 v2 features. Phase 4 modelling features are exactly these **72**
(store groups `location`, `market_structure`, `price_history`, `seasonality`, `state_pooled`;
key columns `commodity_id/state_id/district_id/mandi_id/price_date` are keys, not features;
mandi/district identity never enters as a numeric feature):

- **price_history (39):** `days_since_last_obs`, `last_known_price`, `momentum_30_90`,
  `momentum_7_30`, `obs_count_14d`, `obs_count_30d`, `obs_count_365d`, `obs_count_7d`,
  `obs_count_90d`, `price_change_pct_1d`, `price_change_pct_7d`, `price_lag_14d`,
  `price_lag_1d`, `price_lag_30d`, `price_lag_365d`, `price_lag_3d`, `price_lag_7d`,
  `price_lag_90d`, `roll_max_14d`, `roll_max_30d`, `roll_max_365d`, `roll_max_7d`,
  `roll_max_90d`, `roll_mean_14d`, `roll_mean_30d`, `roll_mean_365d`, `roll_mean_7d`,
  `roll_mean_90d`, `roll_min_14d`, `roll_min_30d`, `roll_min_365d`, `roll_min_7d`,
  `roll_min_90d`, `roll_std_30d`, `roll_std_7d`, `roll_std_90d`, `spread_pct_last`,
  `volatility_cv_30d`, `volatility_cv_7d`
- **seasonality (20):** `crop_calendar_known`, `days_since_prev_festival`,
  `days_to_next_festival`, `dom`, `dow`, `doy`, `fin_month`, `fin_year`, `fourier_cos_1`,
  `fourier_cos_2`, `fourier_sin_1`, `fourier_sin_2`, `is_harvest_season`,
  `is_marketing_window`, `is_national_festival_3d`, `is_sowing_season`,
  `is_state_festival_3d`, `month`, `quarter`, `woy`
- **state_pooled (4):** `state_mandis_reporting_7d`, `state_obs_count_7d`,
  `state_roll_mean_30d`, `state_roll_mean_7d`
- **location (4):** `nbr_obs_count_7d`, `nbr_price_mean_30d`, `nbr_price_mean_7d`,
  `region_cluster`
- **market_structure (5):** `completeness_90d`, `freshness_days`, `grade_last`, `mandi_type`,
  `variety_last`

**Exclusions (frozen):** the 6 `arrivals_*` features (arrival quantity is 0/4,108,636 non-null
rows — all-null feed) and the 9 `weather_*` features (no weather source table exists). They are
never trained on and never silently imputed.

**Feature-availability metadata stored on every registry row (exact JSON, frozen):**

```json
{
  "arrivals_features": "excluded_all_null",
  "weather_features": "excluded_no_source",
  "feature_version": "v2"
}
```

## 4. Rupee improvement floors (frozen before training)

Approval additionally requires a minimum **absolute** MAE improvement in ₹/quintal, set per
commodity as **3% of the pair's median modal price, rounded down to the nearest ₹5**
(medians probed 2026-11-26 from `daily_mandi_price_aggregates`, Karnataka, full window):

| Commodity | ID | State rows | Median modal (₹/qtl) | Floor (₹/qtl) |
|---|---|---|---|---|
| Ragi (Finger Millet) | 795 | 652 | 3,373.50 | **100** |
| Tomato | 844 | 2,478 | 1,200.00 | **35** |
| Onion | 780 | 1,522 | 1,800.00 | **50** |
| Beans | 866 | 2,086 | 3,500.00 | **105** |

## 5. Models

1. **Reference set (unchanged):** the four Phase 3 baselines — `naive`, `seasonal_naive`,
   `ma7`, `ma30` (`baselines/models.py`, `baseline-v1`) — scored on the identical paired points.
2. **Primary — LightGBM quantile GBDT:** `objective='quantile'`, α ∈ {0.1, 0.5, 0.9}; one
   winning hyperparameter config shared by all quantiles and horizons per pair (selected per §6).
3. **Challenger & hierarchy base — Ridge on log1p(price):** `sklearn.linear_model.Ridge`,
   target `log1p(modal_price)`, prediction `expm1`. Also serves as the state-level base model
   in the §7 hierarchy.

**Minimum train rows (frozen): 180.** A pair with fewer than 180 training rows gets **no**
GBDT and no Ridge model — baselines remain the only reference and the outcome is recorded as a
rejection with reason `insufficient_train_rows`.

**Positivity gate before log1p (frozen):** training targets are asserted `> 0` before
`log1p`. If any zero/negative price reaches the training set, training for that model aborts,
the rows are traced to their `data_quality_score`/`is_outlier` flags, and the failure is
recorded as a rejection — never a silent clip or silent transformation.

## 6. Determinism & hyperparameter search (frozen)

**LightGBM fixed params (every fit):** `seed=42`, `deterministic=True`, `force_row_wise=True`,
`num_threads=1`, `bagging_seed=42`, `feature_fraction_seed=42`. Training rows are sorted by
`(mandi_id, price_date)` before fitting. Two runs with the same seed and data hash must produce
bitwise-identical predictions (tested).

**Candidate set:** 25 configs = the default below plus 24 drawn without replacement from the
grid `n_estimators {200,400,800} × learning_rate {0.03,0.05,0.1} × num_leaves {7,15,31} ×
min_child_samples {10,20,40} × feature_fraction {0.8,1.0} × bagging_fraction {off,0.8 (freq 1)}
× lambda_l2 {0,1}` with `numpy.random.default_rng(20261126)`. The exact 24 (frozen):

| # | n_est | lr | leaves | min_child | feat_frac | bagging | l2 |
|---|---|---|---|---|---|---|---|
| 1 | 200 | 0.03 | 7 | 20 | 1.0 | 0.8 | 0 |
| 2 | 200 | 0.03 | 15 | 40 | 1.0 | off | 1 |
| 3 | 200 | 0.05 | 15 | 20 | 0.8 | 0.8 | 1 |
| 4 | 200 | 0.05 | 31 | 20 | 1.0 | 0.8 | 0 |
| 5 | 200 | 0.10 | 7 | 10 | 0.8 | off | 1 |
| 6 | 200 | 0.10 | 31 | 20 | 0.8 | off | 1 |
| 7 | 400 | 0.03 | 7 | 40 | 0.8 | 0.8 | 1 |
| 8 | 400 | 0.03 | 15 | 10 | 1.0 | off | 0 |
| 9 | 400 | 0.03 | 15 | 40 | 0.8 | 0.8 | 1 |
| 10 | 400 | 0.03 | 15 | 40 | 1.0 | 0.8 | 1 |
| 11 | 400 | 0.03 | 31 | 20 | 1.0 | 0.8 | 0 |
| 12 | 400 | 0.05 | 7 | 10 | 1.0 | off | 1 |
| 13 | 400 | 0.05 | 7 | 40 | 0.8 | 0.8 | 0 |
| 14 | 400 | 0.05 | 7 | 40 | 0.8 | 0.8 | 1 |
| 15 | 400 | 0.05 | 15 | 10 | 0.8 | off | 0 |
| 16 | 400 | 0.05 | 15 | 10 | 0.8 | 0.8 | 0 |
| 17 | 400 | 0.10 | 7 | 10 | 1.0 | off | 0 |
| 18 | 400 | 0.10 | 7 | 20 | 1.0 | off | 1 |
| 19 | 400 | 0.10 | 31 | 20 | 1.0 | off | 1 |
| 20 | 800 | 0.03 | 7 | 40 | 1.0 | off | 0 |
| 21 | 800 | 0.03 | 15 | 10 | 0.8 | off | 1 |
| 22 | 800 | 0.05 | 15 | 40 | 0.8 | off | 1 |
| 23 | 800 | 0.05 | 31 | 20 | 0.8 | 0.8 | 0 |
| 24 | 800 | 0.10 | 31 | 10 | 1.0 | 0.8 | 0 |
| default | 400 | 0.05 | 15 | 20 | 1.0 | off | 0 |

`bagging_fraction=off` means the parameter is not passed (no row subsampling).

**Selection rule (frozen):** argmin of the pooled pinball loss at α = 0.5 across all origins ×
horizons on shared validation points, per pair. The winning config is shared by all three
quantiles and all four horizons. Ridge has no search (α = 1.0 fixed).

## 7. Sparse-mandi hierarchy (frozen)

Prediction at (mandi, target date) = **base state-model output × shrinkage ratio**, applied
identically to q10/q50/q90, then sorted (§8).

- **Tier A — mandi-level GBDT:** only when the mandi has ≥ **730** observations **and** ≥
  **18 months** of history inside the training window. **Not lowered for the current four
  Karnataka pairs.**
- **Tier B — mandi residual ratio:** mandi has ≥ **40** pre-origin observations:
  `ratio = (n·median(actual/pred) + 10·1) / (n + 10)` computed **strictly on rows with
  observation date ≤ origin**.
- **Tier C — district ratio:** mandi too thin for Tier B → same shrunk-ratio form at district
  level with the same prior (n₀ = 10), requiring ≥ **10** pre-origin district observations.
- **Tier D — state model untouched:** ratio = 1 whenever the district data is also insufficient.

**Leakage rules for ratios (tested, frozen):** ratios use only pre-origin observations; no
future actual price may enter a ratio; mutating or deleting source rows at or after an origin
must not change earlier ratio values or earlier predictions.

## 8. Prediction intervals (frozen)

- **80% prediction intervals** from quantile α = 0.1 (lower) and α = 0.9 (upper), q50 as the point forecast.
- **Quantile crossing:** both the **raw crossing rate and the post-sort crossing rate are
  reported**. Crossing is resolved by sorting q10 ≤ q50 ≤ q90 (post-sort); approval requires the
  post-sort crossing rate to be 0 by construction.
- **Coverage acceptance band: 70–90%** empirical coverage of the 80% PI, pooled per
  (pair, horizon) over shared points.
- Fallback order when quantile coverage misses the band: conformal symmetric intervals from
  pre-origin residuals; if the fallback also misses the band, intervals are marked
  `uncalibrated` and the model is **not servable** (recorded as rejected).

## 9. Approval gate (frozen)

Evaluated per (pair, horizon) on the mandi-grain pooled shared points (state-grain results
reported alongside). A model is **`approved`** only when **all** hold:

1. n ≥ 30 shared points;
2. vs **naive** AND vs **seasonal_naive**: `MAE(model) < 0.97 × MAE(baseline)`
   **(≥ 3% relative improvement)** AND `MAE(baseline) − MAE(model) ≥ floor(§4)`
   **AND** `WAPE(model) < WAPE(baseline)`;
3. **MAE and WAPE are co-primary approval metrics** (both must beat both baselines per rule 2);
4. interval coverage in the 70–90% band and post-sort crossing rate 0;
5. bitwise reproducibility on re-run (same seed + data hash).

- **`approved_with_caution`:** passes 1–5 except the model does **not** beat **both** MA7 and
  MA30 on MAE. It may be served only with a **visible limited-improvement warning** and is never
  presented as fully approved.
- **`rejected`:** everything else — recorded with the failing criterion, never hidden.
- **MAPE is reported, never gating** (unstable for low/near-zero prices).

## 10. Model registry & artefacts (frozen)

`db/init/012_phase4_models.sql` creates schema `models`:

- **`model_registry`** — `model_id` text PK (format `p4-<lgbm|ridge>-<commodity_id>-<state_id>-v<p4 version>`,
  e.g. `p4-lgbm-795-121-v1`); `commodity_id`, `state_id`, `district_id` (null), `mandi_id`
  (null = state-level); `model_type` (`lgbm_quantile` | `ridge_log1p`); `model_version`
  (`p4-v1`); `feature_list` jsonb (exact §3 list); `hyperparameters` jsonb; `train_start`,
  `train_end` (training cutoff date); `training_data_hash`; `backtest_metrics` jsonb
  (MAE/WAPE/MAPE/MASE/rel-MAE/directional accuracy/coverage/crossing/comparisons);
  `approval_status` CHECK in (`pending`,`approved`,`approved_with_caution`,`rejected`);
  `approval_reason` text; `feature_availability` jsonb (§3 exact JSON); `artefact_path`;
  `artefact_sha256`; `created_by` (`phase4-train`); `created_at`.
- **`model_predictions`** — model_id, run_tag, issue_date, target_date, horizon_days, y_pred,
  y_lower, y_upper, confidence_level (`80% (validated)` only when coverage is in-band, else
  `uncalibrated`), model_version, training_cutoff_date, created_at.
- **Artefacts:** `services/forecast/artifacts/<model_id>/` — `model.txt` (LightGBM
  `save_model`) or `model.joblib` (Ridge), plus `feature_list.json` and `metrics.json`.

**Hash formats (frozen):**
- `artefact_sha256` = `"sha256:" + 64 lowercase hex` over the exact bytes of the artefact file as written.
- `training_data_hash` = `"sha256:" + 64 lowercase hex` over the UTF-8 bytes of
  `df.sort_values(["mandi_id","price_date"]).to_csv(index=False)` for the training frame actually
  used (pandas default CSV rendering, LF line endings).

A final refit on the full window is stored as an artefact but marked **non-servable** until
approved; approval transitions are registry rows, never registry edits of history.

## 11. Final leaderboard (frozen columns)

Model · Commodity · State · Horizon · MAE · WAPE · MAPE · Directional accuracy ·
vs naive · vs seasonal-naive · vs MA7 · vs MA30 · Interval coverage · Approval status ·
Approval reason. Directional accuracy = fraction of shared points where
`sign(y_pred − last_known_price) = sign(y_actual − last_known_price)`; `last_known_price` is the
feature-store value at the issue date. Exposed as a SQL view joining `models` vs the four baselines.

## 12. Required tests (frozen mapping)

| Test | File |
|---|---|
| Commodity-state isolation (no cross-pair training rows) | `tests/test_phase4_isolation.py` |
| Bitwise reproducibility | `tests/test_phase4_reproducibility.py` |
| Post-cutoff perturbation leakage | `tests/test_phase4_leakage.py` |
| Hierarchy ratio leakage (pre-origin ratios; mutate/delete ≥ origin ⇒ earlier ratios/predictions unchanged; < 40 pre-origin obs ⇒ no Tier B; insufficient district data ⇒ state fallback; no future actual in ratios) | `tests/test_phase4_leakage.py` |
| Quantile crossing handling (raw + post-sort rates; sort resolution) | `tests/test_phase4_intervals.py` |
| Interval coverage validation (synthetic noisy series) | `tests/test_phase4_intervals.py` |
| Minimum-train gate (180 rows) | `tests/test_phase4_registry.py` |
| Model registry round trip (incl. hash) | `tests/test_phase4_registry.py` |
| Approval / rejection transitions (incl. `approved_with_caution`) | `tests/test_phase4_registry.py` |
| Ragi (795) × Karnataka end-to-end on the real DB | `tests/test_phase4_e2e.py` |
| Tomato (844) × Karnataka end-to-end on the real DB | `tests/test_phase4_e2e.py` |

## 13. Verification discipline (frozen)

After each implementation commit: run the touched test files and report the **real** command
output. At the end: run the full suite and report actual output. Tests are never claimed
passing unless they actually ran and passed in the same turn.

## 14. Documentation deliverables (frozen)

- `docs/forecasting/PHASE_4_MODELS.md` with sections: experiment contract (pointer here),
  training results, backtest results, approved models, rejected models, known limitations,
  next-phase recommendation; includes the §11 leaderboard.
- `PLAN.md` §16 carries Phase 4 status; **§4 stays untouched** (legacy v1 engine, superseded
  2026-11-25). Raw data is never deleted or destructively modified.

---

## Precondition (not part of the contract, in force)

Phase 4 implementation begins only after: (1) Phase 2 rebuild close-out — final feature-store
row count, checksum diff vs the 1,549-key snapshot (`6f0e9d7eeb0b`), leakage probe, full
160-test suite — succeeds; (2) the Phase 3 `--commit` backtest is run, persisted and committed;
(3) the user approves this contract.
