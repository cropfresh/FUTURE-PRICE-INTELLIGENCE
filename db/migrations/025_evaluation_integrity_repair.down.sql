-- 025 down — remove the evaluation integrity layer.
-- No evaluation or price row was written by 025, so dropping the columns
-- restores the pre-025 shape exactly; the ledger rows it added are removed by
-- the (gap_start, gap_end, source) key it inserted.
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS public.v_accuracy_claim_check;
DROP VIEW IF EXISTS market_intel.v_series_continuity_sli;

DROP VIEW IF EXISTS public.v_live_accuracy_by_horizon;
CREATE VIEW public.v_live_accuracy_by_horizon AS
 SELECT horizon_bucket,
    count(*) AS n,
    avg(pct_error) AS mape,
    percentile_cont(0.5::double precision) WITHIN GROUP (ORDER BY pct_error::double precision) AS median_ape,
    avg(signed_pct_error) AS bias,
    avg(CASE WHEN direction_correct THEN 1.0 ELSE 0.0 END)
        FILTER (WHERE direction_correct IS NOT NULL) AS directional_accuracy,
    count(*) FILTER (WHERE direction_correct IS NULL) AS unjudged,
    count(DISTINCT commodity) AS commodities,
    min(forecast_for_date) AS first_date,
    max(forecast_for_date) AS last_date
   FROM public.forecast_evaluations
  WHERE actual_price > 0::numeric
  GROUP BY horizon_bucket;

DROP INDEX IF EXISTS public.ux_forecast_evaluations_key;

ALTER TABLE public.forecast_evaluations
    DROP CONSTRAINT IF EXISTS forecast_evaluations_quality_flag_check;

ALTER TABLE public.forecast_evaluations
    DROP COLUMN IF EXISTS quality_flag,
    DROP COLUMN IF EXISTS forecast_generated_at,
    DROP COLUMN IF EXISTS bias_pct,
    DROP COLUMN IF EXISTS bias_error,
    DROP COLUMN IF EXISTS lead_days;

DELETE FROM market_intel.known_upstream_gaps
 WHERE (gap_start, gap_end, source) IN (
       (DATE '2025-11-07', DATE '2025-11-28', 'data.gov.in'));

COMMIT;
