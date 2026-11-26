# Live monitoring

**STATUS:** APPROVED - implemented (monitoring code; 2-week live window not yet accumulated)
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** `services/forecast/scripts/evaluate_live.py`; `market_intel.forecast_actuals` (db/init/007_live_monitoring.sql); metrics endpoint `GET /api/v1/accuracy/summary`.

## What runs daily

After ingestion, the daily job compares every served forecast with the actual
mandi price once the actual arrives:

- match forecasts to actuals on (commodity, mandi, forecast_for_date)
- compute per observation: absolute % error, signed % error, and whether the
  forecast direction (up/down vs the last observed price) was correct
- store rows in `market_intel.forecast_actuals` (never overwrite; one row per
  forecast run evaluated)

Aggregates, refreshed daily and queryable via the API:

- MAPE and median absolute % error
- directional accuracy and bias
- number of evaluated forecasts and number of UNTESTED forecasts
- data freshness (max arrival_date) and last successful ingestion

## Live vs backtest

Live MAPE is tracked **separately** from backtest MAPE. Both are published:

- backtest MAPE — `model_selection.holdout_mape` (held-out test fold)
- live MAPE — `market_intel.forecast_actuals` since the monitoring start date

A model whose live MAPE drifts far above its backtest MAPE is flagged
(`forecast_accuracy_degradation` alert) and loses VALIDATED status until
re-reviewed.

## Production-ready rule

A pair may be called production-ready only after its live monitoring window
covers at least 2 weeks of evaluated forecasts, on top of the backtest gate
(see backtest_methodology.md §Gate logic). Until then, even gate-passing
pairs are labelled "backtest-validated, live monitoring in progress".

## Where to look

- dashboard accuracy section: forecast-vs-actual table, error distribution,
  latest live MAPE, counts of evaluated/untested forecasts, data freshness
- API: `GET /api/v1/accuracy/summary`
- SQL: `select * from market_intel.forecast_actuals order by evaluated_at desc`
