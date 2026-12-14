-- 023_evaluation_integrity.down.sql — revert the evaluation columns and views.
\set ON_ERROR_STOP on

DROP VIEW IF EXISTS public.v_evaluation_baseline;
DROP VIEW IF EXISTS public.v_accuracy_lift;
DROP VIEW IF EXISTS public.v_live_accuracy_by_model;
DROP VIEW IF EXISTS public.v_live_accuracy_by_horizon;

DROP INDEX IF EXISTS public.idx_forecast_evaluations_commodity_date;
DROP INDEX IF EXISTS public.idx_forecast_evaluations_bucket;

ALTER TABLE public.forecast_evaluations
    DROP COLUMN IF EXISTS horizon_bucket,
    DROP COLUMN IF EXISTS model_family,
    DROP COLUMN IF EXISTS gap_age_days,
    DROP COLUMN IF EXISTS origin_price,
    DROP COLUMN IF EXISTS origin_date;

DELETE FROM market_intel.schema_migrations
WHERE filename = '023_evaluation_integrity.up.sql';
