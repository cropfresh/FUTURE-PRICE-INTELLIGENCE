-- 025 — live evaluation integrity repair (Phase A, P0/P1)
--
-- Why this exists, in the order the evidence appeared on 2026-12-14:
--
-- 1. `horizon_days` on a forecast is the run's window offset. It is not the
--    lead time of the row: price_forecasts carries rows whose generated_at is
--    *after* their forecast_for_date (628 rows on the dev DB), because daily
--    re-runs rewrite a rolling window. Scoring those as forecasts is look-ahead.
-- 2. `signed_pct_error` is (predicted - actual). The reporting convention asked
--    for is (actual - predicted): a positive number must mean the market came in
--    above the forecast. There was no absolute signed-bias column at all.
-- 3. `forecast_evaluations` had no unique key, so `ON CONFLICT DO NOTHING`
--    never conflicted and every re-run of the evaluator duplicated rows.
-- 4. The published backtest benchmark (horizon_selection.mape) is the min of
--    four models measured on the same folds used to pick the winner. The honest
--    number (model_selection.holdout_mape, final fold never used for selection)
--    is already in the DB but was not the one quoted.
--
-- Nothing here deletes a price row or an evaluation. Existing rows keep their
-- values; new columns are backfilled deterministically from price_forecasts.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/025_evaluation_integrity_repair.up.sql
\set ON_ERROR_STOP on

BEGIN;
SET LOCAL statement_timeout = '300s';

-- ---------------------------------------------------------------------------
-- 1. Columns: true lead, signed bias in the reporting convention, provenance
-- ---------------------------------------------------------------------------
ALTER TABLE public.forecast_evaluations
    ADD COLUMN IF NOT EXISTS lead_days integer,
    ADD COLUMN IF NOT EXISTS bias_error numeric,
    ADD COLUMN IF NOT EXISTS bias_pct numeric,
    ADD COLUMN IF NOT EXISTS forecast_generated_at timestamptz,
    ADD COLUMN IF NOT EXISTS quality_flag text;

ALTER TABLE public.forecast_evaluations
    DROP CONSTRAINT IF EXISTS forecast_evaluations_quality_flag_check;
ALTER TABLE public.forecast_evaluations
    ADD CONSTRAINT forecast_evaluations_quality_flag_check
        CHECK (quality_flag IS NULL OR quality_flag IN ('ok', 'lookahead', 'no_origin'));

COMMENT ON COLUMN public.forecast_evaluations.lead_days IS
    'True lead: forecast_for_date - data_cutoff_date of the run that issued the row.';
COMMENT ON COLUMN public.forecast_evaluations.bias_error IS
    'Signed bias, actual - predicted (positive = market above forecast).';
COMMENT ON COLUMN public.forecast_evaluations.bias_pct IS
    'Signed percentage bias, (actual - predicted) / actual.';
COMMENT ON COLUMN public.forecast_evaluations.quality_flag IS
    'ok | lookahead (issued after its target date) | no_origin (no price observed within the lookback).';

-- ---------------------------------------------------------------------------
-- 2. Deterministic backfill from the issuing run
-- ---------------------------------------------------------------------------
-- One issuing run per evaluation key: prefer a run generated on or before the
-- target date (the only kind that is a forecast), latest such run first. When
-- no such run exists the earliest later run is used and flagged lookahead.
WITH pf AS (
    SELECT DISTINCT ON (commodity, mandi, forecast_for_date, horizon_days, model)
           commodity, mandi, forecast_for_date, horizon_days, model,
           generated_at, data_cutoff_date
      FROM public.price_forecasts
     WHERE forecast_for_date IS NOT NULL
     ORDER BY commodity, mandi, forecast_for_date, horizon_days, model,
              (generated_at::date <= forecast_for_date) DESC,
              generated_at DESC
)
UPDATE public.forecast_evaluations e
   SET lead_days = CASE
           WHEN pf.data_cutoff_date IS NOT NULL
               THEN e.forecast_for_date - pf.data_cutoff_date
           ELSE e.horizon_days END,
       forecast_generated_at = pf.generated_at,
       bias_error = e.actual_price - e.forecast_price,
       bias_pct = CASE WHEN e.actual_price <> 0
                       THEN (e.actual_price - e.forecast_price) / e.actual_price END,
       quality_flag = CASE
           WHEN pf.generated_at::date > e.forecast_for_date THEN 'lookahead'
           WHEN e.origin_price IS NULL THEN 'no_origin'
           ELSE 'ok' END
  FROM pf
 WHERE pf.commodity = e.commodity
   AND pf.mandi = e.mandi
   AND pf.forecast_for_date = e.forecast_for_date
   AND pf.horizon_days = e.horizon_days
   AND pf.model = e.model;

-- Rows with no issuing run in price_forecasts (archived/older model name) keep
-- their stored horizon as the lead and are judged on the fields they have.
UPDATE public.forecast_evaluations
   SET lead_days = coalesce(lead_days, horizon_days),
       bias_error = coalesce(bias_error, actual_price - forecast_price),
       bias_pct = coalesce(bias_pct,
                           CASE WHEN actual_price <> 0
                                THEN (actual_price - forecast_price) / actual_price END),
       quality_flag = coalesce(quality_flag,
                               CASE WHEN origin_price IS NULL THEN 'no_origin'
                                    ELSE 'ok' END)
 WHERE quality_flag IS NULL OR lead_days IS NULL;

-- ---------------------------------------------------------------------------
-- 3. Idempotent scoring key (the evaluator now upserts on it)
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM public.forecast_evaluations
         GROUP BY commodity, mandi, forecast_for_date, horizon_days, model
        HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION 'duplicate evaluation keys exist; resolve before 025';
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ux_forecast_evaluations_key
    ON public.forecast_evaluations
       (commodity, mandi, forecast_for_date, horizon_days, model);

-- ---------------------------------------------------------------------------
-- 4. The served accuracy view: true lead, both statistics, both bias signs
-- ---------------------------------------------------------------------------
-- Kept column names (mape, median_ape, bias, directional_accuracy, unjudged)
-- so existing readers keep working; `bias` stays legacy (predicted - actual)
-- and the requested convention is added beside it.
CREATE OR REPLACE VIEW public.v_live_accuracy_by_horizon AS
SELECT CASE
           WHEN lead_days IS NULL THEN 'unknown'
           WHEN lead_days <= 0 THEN '0'
           WHEN lead_days <= 3 THEN '1-3'
           WHEN lead_days <= 7 THEN '4-7'
           WHEN lead_days <= 14 THEN '8-14'
           WHEN lead_days <= 30 THEN '15-30'
           ELSE '31+' END AS horizon_bucket,
       count(*) AS n,
       avg(pct_error) AS mape,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY pct_error::double precision) AS median_ape,
       avg(signed_pct_error) AS bias,
       avg(CASE WHEN direction_correct THEN 1.0 ELSE 0.0 END)
           FILTER (WHERE direction_correct IS NOT NULL) AS directional_accuracy,
       count(*) FILTER (WHERE direction_correct IS NULL) AS unjudged,
       count(DISTINCT commodity) AS commodities,
       min(forecast_for_date) AS first_date,
       max(forecast_for_date) AS last_date,
       avg(bias_pct) AS bias_actual_minus_predicted,
       count(*) FILTER (WHERE quality_flag <> 'ok') AS excluded_rows
  FROM public.forecast_evaluations
 WHERE actual_price > 0
   AND quality_flag = 'ok'
   AND lead_days >= 1
 GROUP BY 1;

COMMENT ON VIEW public.v_live_accuracy_by_horizon IS
    'Scored forecasts only: lead_days >= 1 and no look-ahead rows. mape is the mean, median_ape the median, bias_actual_minus_predicted the requested sign.';

-- ---------------------------------------------------------------------------
-- 5. The claim check: live vs the benchmark that was actually held out
-- ---------------------------------------------------------------------------
-- horizon_selection.mape is a min over four models on the selection folds;
-- quoting it against a live mean compares an optimistic number with an honest
-- one. This view puts the three numbers side by side, weighted per series so
-- the weighting matches the backtest (one number per commodity/mandi).
CREATE OR REPLACE VIEW public.v_accuracy_claim_check AS
WITH live_series AS (
    SELECT commodity, mandi,
           CASE
               WHEN lead_days <= 3 THEN '1-3'
               WHEN lead_days <= 7 THEN '4-7'
               WHEN lead_days <= 14 THEN '8-14'
               ELSE '15+' END AS horizon_bucket,
           avg(pct_error) AS series_mape
      FROM public.forecast_evaluations
     WHERE quality_flag = 'ok' AND lead_days >= 1 AND actual_price > 0
     GROUP BY 1, 2, 3
), live AS (
    SELECT horizon_bucket,
           count(*) AS series,
           avg(series_mape) AS live_mean_mape,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY series_mape) AS live_median_series_mape
      FROM live_series
     GROUP BY 1
), bt AS (
    SELECT horizon_bucket, count(*) AS series,
           avg(mape) AS selection_mean_mape,
           avg((per_model ->> 'seasonal_naive')::numeric) AS seasonal_naive_mape
      FROM public.horizon_selection
     GROUP BY 1
), holdout AS (
    SELECT count(*) AS series, avg(holdout_mape) AS holdout_mean_mape
      FROM public.model_selection
     WHERE (commodity, mandi) IN (
           SELECT DISTINCT commodity, mandi FROM public.forecast_evaluations)
)
SELECT live.horizon_bucket,
       live.series AS live_series,
       round(live.live_mean_mape, 4) AS live_mean_mape,
       round(live.live_median_series_mape::numeric, 4) AS live_median_series_mape,
       bt.series AS backtest_series,
       round(bt.selection_mean_mape, 4) AS backtest_selection_mape,
       round(bt.seasonal_naive_mape, 4) AS backtest_seasonal_naive_mape,
       round((SELECT holdout_mean_mape FROM holdout), 4) AS backtest_holdout_mape,
       CASE WHEN live.live_mean_mape IS NOT NULL AND bt.selection_mean_mape > 0
            THEN round(live.live_mean_mape / bt.selection_mean_mape, 2) END
           AS live_over_selection,
       false AS apples_to_apples
  FROM live LEFT JOIN bt USING (horizon_bucket)
 ORDER BY live.horizon_bucket;

COMMENT ON VIEW public.v_accuracy_claim_check IS
    'apples_to_apples = false: live is per-series weighted, backtest_selection is min-of-four-models on selection folds, backtest_holdout is per-pair overall. Read the ratio, never a bare live-vs-backtest subtraction.';

-- ---------------------------------------------------------------------------
-- 6. Continuity SLI: top-200 series with >= 24 of the last 26 months
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW market_intel.v_series_continuity_sli AS
WITH horizon AS (
    SELECT date_trunc('month', max(arrival_date))::date AS last_month
      FROM market_intel.mandi_prices
), window_ AS (
    SELECT (last_month - interval '25 months')::date AS first_month,
           last_month
      FROM horizon
), monthly AS (
    SELECT p.commodity_name, p.market_name,
           count(*) AS rows_in_window,
           count(DISTINCT date_trunc('month', p.arrival_date)) AS months_present
      FROM market_intel.mandi_prices p, window_ w
     WHERE p.arrival_date >= w.first_month
     GROUP BY 1, 2
), ranked AS (
    SELECT m.*, row_number() OVER (ORDER BY rows_in_window DESC) AS rank
      FROM monthly m
)
SELECT rank, commodity_name, market_name, rows_in_window, months_present,
       26 AS months_in_window,
       months_present >= 24 AS meets_continuity_slo,
       round(100.0 * months_present / 26, 1) AS coverage_pct
  FROM ranked
 WHERE rank <= 200;

COMMENT ON VIEW market_intel.v_series_continuity_sli IS
    'Continuity SLI: the 200 busiest commodity/mandi series and how many of the last 26 months they cover. SLO: >= 24 months.';

-- ---------------------------------------------------------------------------
-- 7. Re-seed the curated upstream ledger (018 defined it; the table is empty)
-- ---------------------------------------------------------------------------
-- Only the row 018 originally curated from archive evidence is re-seeded here.
-- The 2026-04-22..11-25 hole is deliberately NOT inserted: an archive that stops
-- on 2026-04-21 is not proof that the source lost the days. lab/coverage_audit.py
-- --apply is the only writer allowed to certify an upstream gap, from a live
-- probe; until it does, the hole is visible in v_series_continuity_sli.
INSERT INTO market_intel.known_upstream_gaps
       (gap_start, gap_end, source, reason, evidence)
VALUES
    (DATE '2025-11-07', DATE '2025-11-28', 'data.gov.in',
     'source archive gap',
     '22 consecutive calendar days with zero rows while neighbouring days carry '
     '5,000-8,000 rows; the 2025 archive backfill (public.backfill_mi_state year '
     '2025) covers the whole year, so the days were requested and came back empty.')
ON CONFLICT (gap_start, gap_end, source) DO NOTHING;

COMMIT;
