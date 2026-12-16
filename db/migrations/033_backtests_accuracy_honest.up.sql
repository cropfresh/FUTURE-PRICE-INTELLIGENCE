-- 033_backtests_accuracy_honest.up.sql — published backtests views exclude flagged rows.
--
-- What: recreates the three `backtests` views that aggregate
--       public.forecast_evaluations so they carry the same honesty filter the
--       headline view already has (public.v_live_accuracy_by_horizon filters
--       `quality_flag = 'ok' AND actual_price > 0`):
--         backtests.v_forecast_accuracy
--         backtests.v_forecast_accuracy_by_commodity
--         backtests.v_forecast_vs_actual
--       backtests.v_baseline_leaderboard reads backtests.baseline_metrics, not
--       evaluations, so it is untouched.
-- Why:  scripts/accuracy_report.py publishes from these views; without the
--       filter, a future 'lookahead' or 'no_origin' row would enter the
--       published per-commodity MAPE while the headline view excluded it —
--       two scoreboards telling two stories. Code review 2026-12-15, finding
--       F1 (epic-data-truth, story 1.1/1.4 review). No published number
--       changes today: 0 rows are non-'ok' at apply time.
-- Risk: none to row data (view definitions only). Re-creatable with the
--       matching .down.sql.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/033_backtests_accuracy_honest.up.sql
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
 WHERE quality_flag = 'ok' AND actual_price > 0
 GROUP BY commodity, model, horizon_days;

CREATE OR REPLACE VIEW backtests.v_forecast_accuracy_by_commodity AS
SELECT commodity,
       count(*) AS n,
       avg(abs_error) AS mae,
       avg(abs_error / NULLIF(actual_price, 0)) AS mape,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date
  FROM public.forecast_evaluations
 WHERE quality_flag = 'ok' AND actual_price > 0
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
  FROM public.forecast_evaluations
 WHERE quality_flag = 'ok' AND actual_price > 0;

COMMIT;
