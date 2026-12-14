# Model portfolio, features and benchmark protocol

**STATUS:** APPROVED (documents only) — design for Phase C; no model has been trained against this protocol yet.
**LAST UPDATED:** 2026-12-14
**STATUS EVIDENCE:** 2026-12-14 — current champions read from `public.model_selection` (1,054 entity pairs: holt_winters 331, moving_avg 308, ensemble 187, lightgbm 119, seasonal_naive 109) and `public.horizon_selection` (8,553 horizon pairs, no GBDT champion); lightgbm/xgboost/catboost/statsmodels import successfully in `services/forecast/.venv`.

Companion to `initiative-fpi-multihorizon.md` (REQ-20…REQ-26, OKR-1, OKR-6).

## 1. Two feature blocks

| Block | Used by | Grain | Contents |
| --- | --- | --- | --- |
| Daily-origin | 7, 14, 30 d | series × origin date | price lags (1/3/7/14/28), rolling mean and volatility, calendar harmonics, arrival presence, gap age, MSP ratio, weather anomaly through the origin date |
| Weekly/monthly panel | 60, 90, 120, 180 d | commodity × state and commodity × district × month/week | same-month-last-year price level, seasonal index, harvest/sowing window flag, cumulative rainfall anomaly, MSP floor, futures basis where present |

Both blocks are restricted to values dated on or before the origin date; the daily block is not permitted to feed a 180-day model through lag chaining, because that would smuggle a stepped rollout into a direct horizon (REQ-21).

Feature definitions live in `features.calendar_daily`, `features.weather_daily`, `market_intel.msp_series`, `features.futures_daily` and the price store; this document names them, it does not redefine them.

## 2. Candidate families

| Family | Role in the portfolio | Interval method | Status today |
| --- | --- | --- | --- |
| Naive (last observed) | Floor every model must beat | none (point only) | implemented; 0 champions recorded |
| Seasonal naive (same period last year) | Floor for seasonal series | none | implemented; 1,886 horizon champions |
| LightGBM | Pooled tabular regressor, primary short and medium horizon candidate | quantile objective at P10/P50/P90 | library installed; 119 of 1,054 entity champions |
| XGBoost | Non-linear lag/weather/MSP interaction candidate | quantile regression at P10/P50/P90 | library installed; never a champion yet |
| CatBoost | High-cardinality entity categoricals (commodity, variety, grade, state, district, mandi) | quantile regression | library installed; never a champion yet |
| Ridge / regularized linear | Stabilizer for shallow or noisy series | residual quantiles | reference exists in the selection registry; not trained per horizon |
| Weighted or stacked ensemble | Blend where a blend wins out-of-time | inherits member quantiles, re-weighted | `ensemble` is a current champion (187 entity pairs) but blends the statistical members only |

Every family is trained per horizon. A family may win at one horizon and lose at the next; that is expected and is why selection is per (entity, horizon).

## 3. Walk-forward protocol

- **Splits:** expanding-window walk-forward with monthly fold boundaries; a fold's origin dates are disjoint from its training dates. All families see identical folds, identical rows and identical entity sets — a comparison across different folds is invalid.
- **Out-of-time only:** no random split, no shuffle, no fold where the training window contains the evaluation date.
- **Leakage guard:** the harness asserts `max(feature_date) <= origin_date` for every fold before any model sees the frame; a violation fails the run (REQ-19, INV-2).
- **Minimum history:** 90 daily observations for horizons ≤ 30 d, 24 monthly observations for horizons ≥ 60 d; series below the minimum are excluded from the benchmark and served as `insufficient_history`.
- **Degenerate series:** a series whose actual price falls below the minimum scoring price is excluded from the percentage-error aggregate and counted separately. This is the rule that stops a 13,088 % row from setting a bucket's mean.
- **Reproducibility:** fixed seeds, fold boundaries and feature snapshots recorded with the benchmark so a re-run reproduces the table.

## 4. Metrics and reporting rules

| Metric | Definition | Reported by |
| --- | --- | --- |
| MAPE | mean absolute percentage error, median and mean shown separately | horizon, model family, crop class, entity level |
| MAE | mean absolute error in ₹/quintal | same |
| Bias | mean signed percentage error, direction and magnitude | same |
| Directional accuracy | share of folds whose predicted direction matched actual | same |
| Baseline lift | 1 − (model MAPE ÷ naive MAPE) at the same fold | same |
| Interval coverage | share of actuals inside P10–P90, target 80 % ± 5 points | horizon and crop class |

A model is reported as beating the baseline only when its median MAPE is lower on the same folds. Interval coverage outside 75–85 % is a calibration defect and is stated in the closeout report rather than smoothed over.

## 5. Hierarchical reconciliation

Order: commodity national level → state level → district level → mandi level. A mandi forecast is reconciled toward its district and state seasonal structure only when the mandi's own history is too short to support its horizon; otherwise the mandi forecast stands and the aggregate is the sum of its children. Reconciliation is recorded per forecast so the accuracy table can separate reconciled from unreconciled rows.

The rule exists because a mandi with 19 months of history cannot carry a 180-day seasonal claim on its own evidence (see the continuity baseline: 0 of the top-200 series reach 24 of the last 26 months).

## 6. Champion selection and promotion

- Champion = lowest median MAPE on the walk-forward folds for that (entity, horizon).
- The naive and seasonal-naive baselines are championships, not fallbacks: if no ML family beats them, the baseline is stored as the champion (REQ-26).
- Promotion is per (entity, horizon); a new champion must beat the incumbent on a fresh fold set, not on the folds that selected the incumbent.
- Every served forecast stores its champion's name, fold count, observation count and measured error, so `/api/v1/accuracy/summary` can attribute a number to a model.

## 7. Benchmark table (Phase F deliverable)

Filled by the Phase C run; `—` means not measured yet. Values are median MAPE on identical folds, with naive lift in the last column.

| Horizon | Naive | Seasonal naive | LightGBM | XGBoost | CatBoost | Ridge | Ensemble | Champion | Lift vs naive |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7 d | — | — | — | — | — | — | — | — | — |
| 30 d | — | — | — | — | — | — | — | — | — |
| 90 d | — | — | — | — | — | — | — | — | — |
| 180 d | — | — | — | — | — | — | — | — | — |

The current live-vs-backtest gap is the context this table must close: live 19.46 % at 1–3 d against a 4.73 % backtest median, with directional accuracy of 48.5 % — a coin flip. A 7-day row that reproduces either number without explaining the other is a failed benchmark.

## 8. Execution discipline (INV-9)

- `statement_timeout` is set per session before any build query; a long build raises rather than holding locks.
- `work_mem='1GB'` and `enable_nestloop=off` are scoped to the 28M-row analytical or build step that needs them, applied with `SET LOCAL` inside that step, and never written into cluster configuration.
- Each logical step commits on its own, so a failed phase leaves the previous state intact and resumable.
- Zero `ZZTest*` / `ZZFeatureDistrict*` rows and no orphaned background process remain at the end of a run (INV-8).
