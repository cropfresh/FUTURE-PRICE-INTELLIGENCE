-- 033_backtests_accuracy_honest.down.sql — restore the pre-033 view definitions.
--
-- Restores exactly the definitions captured from pg_get_viewdef on
-- 2026-12-15 before 033 (no quality_flag filter).
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/033_backtests_accuracy_honest.down.sql
\set ON_ERROR_STOP on

BEGIN;

CREATE OR REPLACE VIEW backtests.v_forecast_accuracy AS
SELECT commodity,
       model,
       horizon_days,
       count(*) AS n,
       avg(abs_error) AS mae,
       avg(abs_error / NULLIF(actual_price, 0)) AS mape,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY (abs_error / NULLIF(actual_price, 0))::double precision) AS median_ape,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date
  FROM public.forecast_evaluations
 GROUP BY commodity, model, horizon_days;

CREATE OR REPLACE VIEW backtests.v_forecast_accuracy_by_commodity AS
SELECT commodity,
       count(*) AS n,
       avg(abs_error) AS mae,
       avg(abs_error / NULLIF(actual_price, 0)) AS mape,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date
  FROM public.forecast_evaluations
 GROUP BY commodity;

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

COMMIT;
