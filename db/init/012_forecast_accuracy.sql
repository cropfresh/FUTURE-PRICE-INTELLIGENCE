-- Future Price Intelligence — live forecast accuracy tracking.
--
-- `forecast_evaluations` already stores one row per evaluated forecast
-- (model forecast, reported actual, absolute error). This migration:
--   1. makes re-evaluation idempotent (one row per pair/date/model/horizon),
--   2. exposes the comparison as views in the `backtests` schema, next to the
--      offline baseline results, so MAPE/MAE per commodity have one home.
--
-- The actual price is the same daily aggregate the forecaster was fitted on
-- (app/forecasting/series.py): plain mean modal price, or arrival-weighted
-- VWAP when `arrivals_tonnes` is present. `evaluate_yesterday()` applies that
-- rule, not a raw mandi_prices row (a pair/date can have several varieties).

CREATE SCHEMA IF NOT EXISTS backtests;

-- Collapse duplicates created before the unique index existed. Keep the
-- first evaluation of each forecast.
DELETE FROM public.forecast_evaluations a
USING public.forecast_evaluations b
WHERE a.ctid < b.ctid
  AND a.commodity = b.commodity
  AND a.mandi = b.mandi
  AND a.forecast_for_date = b.forecast_for_date
  AND a.model = b.model
  AND a.horizon_days = b.horizon_days;

CREATE UNIQUE INDEX IF NOT EXISTS uq_forecast_evaluations
    ON public.forecast_evaluations
       (commodity, mandi, forecast_for_date, model, horizon_days);

-- One row per evaluated forecast: forecast and actual side by side.
CREATE OR REPLACE VIEW backtests.v_forecast_vs_actual AS
SELECT commodity,
       mandi,
       forecast_for_date,
       model,
       horizon_days,
       forecast_price,
       actual_price,
       actual_price - forecast_price AS error,
       abs_error,
       abs_error / NULLIF(actual_price, 0) AS abs_pct_error,
       evaluated_at
FROM public.forecast_evaluations;

COMMENT ON VIEW backtests.v_forecast_vs_actual IS
    'Evaluated forecasts: model forecast and reported mandi price side by side, with signed error, absolute error and absolute percentage error.';

-- Per commodity / model / horizon over all evaluated forecasts. For a rolling
-- window, aggregate v_forecast_vs_actual with a forecast_for_date filter:
--   SELECT commodity, count(*), avg(abs_error) AS mae,
--          avg(abs_error / NULLIF(actual_price, 0)) AS mape
--   FROM backtests.v_forecast_vs_actual
--   WHERE forecast_for_date >= current_date - 30
--   GROUP BY commodity ORDER BY mape NULLS LAST;
CREATE OR REPLACE VIEW backtests.v_forecast_accuracy AS
SELECT commodity,
       model,
       horizon_days,
       count(*) AS n,
       avg(abs_error) AS mae,
       avg(abs_error / NULLIF(actual_price, 0)) AS mape,
       percentile_cont(0.5) WITHIN GROUP (
           ORDER BY abs_error / NULLIF(actual_price, 0)) AS median_ape,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date
FROM public.forecast_evaluations
GROUP BY commodity, model, horizon_days;

COMMENT ON VIEW backtests.v_forecast_accuracy IS
    'Per commodity/model/horizon MAE and MAPE over every evaluated live forecast (all history).';

-- The requested per-commodity rollup.
CREATE OR REPLACE VIEW backtests.v_forecast_accuracy_by_commodity AS
SELECT commodity,
       count(*) AS n,
       avg(abs_error) AS mae,
       avg(abs_error / NULLIF(actual_price, 0)) AS mape,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date
FROM public.forecast_evaluations
GROUP BY commodity;

COMMENT ON VIEW backtests.v_forecast_accuracy_by_commodity IS
    'Per commodity MAE and MAPE over every evaluated live forecast (all history).';
