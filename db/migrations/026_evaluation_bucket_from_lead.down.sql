-- 026 down — restore the horizon_days bucket and drop the OKR-2 log.
--
-- The expression below is byte-for-byte what 023 installed (as PostgreSQL
-- rendered it in information_schema.generation_expression). Restoring it puts
-- the bucket back on the requested window offset, which is the state 025 left.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/026_evaluation_bucket_from_lead.down.sql
\set ON_ERROR_STOP on

BEGIN;

ALTER TABLE public.forecast_evaluations
    ALTER COLUMN horizon_bucket SET EXPRESSION AS (
        CASE
            WHEN horizon_days IS NULL THEN NULL
            WHEN horizon_days <= 3 THEN '1-3'
            WHEN horizon_days <= 7 THEN '4-7'
            WHEN horizon_days <= 14 THEN '8-14'
            WHEN horizon_days <= 30 THEN '15-30'
            WHEN horizon_days <= 90 THEN '31-90'
            WHEN horizon_days <= 180 THEN '91-180'
            ELSE '180+'
        END
    );

DROP TABLE IF EXISTS market_intel.evaluation_quality_log;

COMMIT;
