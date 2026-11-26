# Backtest methodology

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** `services/forecast/scripts/backtest.py` + `services/forecast/scripts/backtest_horizons.py`; verified run 2026-11-25 (see PLAN.md §accuracy).

## The series being forecast

One price per (commodity, market, date), loaded through
`app/forecasting/series.py` — the **same** loader the serving engine uses, so
the backtested series and the served series are identical by construction.

Aggregation rule for multiple rows on the same mandi-day:

- default (`FPI_AGG_METHOD=vwap_auto`): volume-weighted average of
  `modal_price` using `arrivals_tonnes` when present and positive; falls back
  to the plain average when arrivals are missing/zero
- `mean` / `median` / `min` force the simple aggregate
- zero and NULL modal prices are dropped (missing data, not free produce)
- the method in force is stored on every forecast row
  (`price_forecasts.aggregation_method`) and in the backtest output

Historical context: ~41% of mandi-days have multiple source rows with prices
differing substantially; the pre-overhaul backtest used `min(modal_price)`
while the server used raw rows — that inconsistency is fixed by this loader.

## Walk-forward cross-validation

For each pair with enough history (default ≥ 90 daily observations):

1. sort the daily series by date
2. cut it into expanding folds: train on `series[:cut]`, forecast the next
   HORIZON days, score against actuals
3. roll `cut` forward and repeat
4. **never** use future data to predict the past (no shuffling, no global
   scaling, no same-day statistics)

Candidate models: seasonal-naive, moving average, Holt-Winters (statsmodels,
with a moving-average fallback when it fails to converge), LightGBM when
installed and history is long enough.

## Split

- **training period** — everything before the validation window
- **validation period** — later folds used for model selection and gate
  threshold tuning; `model_selection.mape` is the validation score
- **held-out test period** — the most recent fold only. Model choice, features
  and threshold are frozen before it is scored; `model_selection.holdout_mape`
  is the test score and the only number that may be published as accuracy

## Metrics

Per fold and per horizon (1, 3, 7, 14, 30 days in `backtest_horizons.py`):

- MAPE (as defined in evaluation_policy.md)
- MAE, RMSE
- bias (mean signed error)
- directional accuracy: share of observations where the forecast move
  (up/down vs last observed price) matches the actual move
- naive-baseline MAPE on the same observations

## Gate logic (per pair)

A pair is served as VALIDATED only when all hold:

1. enough history (≥ 90 daily observations)
2. a valid current backtest exists for the pair
3. it beats the naive baseline on the held-out fold
4. its holdout MAPE is within the configured gate
   (`FPI_GATE_MAPE`, default 0.12, i.e. 12%)
5. live monitoring has ≥ 2 weeks of forecast-vs-actual results
   (live_monitoring.md) before "production-ready" is claimed

Pairs that fail (3) or (4) are NOT_RECOMMENDED; pairs without a backtest are
UNTESTED. The API and dashboard surface `evaluation_status` on every forecast
and default to serving only VALIDATED rows (`validated_price_forecasts` view).

## Reproducing a result

```
cd services/forecast
.venv/bin/python scripts/backtest.py --top 500          # all pairs, 7-day gate
.venv/bin/python scripts/backtest_horizons.py           # 1/3/7/14/30-day detail
psql "$DATABASE_URL" -c "select * from model_selection order by tested_at desc"
```

Results land in `model_selection` (validation + holdout + naive), `model_registry`
(model/version/status), and `forecast_evaluations` (per-observation errors).
