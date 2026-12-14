-- 023_evaluation_integrity.up.sql — live evaluation gets an auditable baseline.
--
-- Why: public.forecast_evaluations stored pct_error but left direction_correct
-- NULL whenever the calendar origin day (forecast_for_date - horizon_days) had
-- no reported price. With the 2026-04-22..11-25 upstream hole that was 131 of
-- 559 rows, and the direction column silently stopped meaning anything.
--
-- What this migration adds:
--   * origin_date      — the day the forecast was issued from,
--   * origin_price     — last *observed* pair price on or before origin_date,
--   * gap_age_days     — how stale that observation was (0 = same day),
--   * horizon_bucket   — generated from horizon_days, so live and backtest
--                        buckets can never drift apart,
--   * model_family     — model grouped to the family the Phase C portfolio uses,
--   * indexes + views  — per-horizon accuracy and live-vs-backtest lift.
--
-- Idempotent: every statement is IF NOT EXISTS / CREATE OR REPLACE.
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/023_evaluation_integrity.up.sql
\set ON_ERROR_STOP on

CREATE TABLE IF NOT EXISTS market_intel.schema_migrations (
    filename   text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now(),
    notes      text
);

ALTER TABLE public.forecast_evaluations
    ADD COLUMN IF NOT EXISTS origin_date     date,
    ADD COLUMN IF NOT EXISTS origin_price    numeric(14, 2),
    ADD COLUMN IF NOT EXISTS gap_age_days    integer,
    ADD COLUMN IF NOT EXISTS model_family    text;

-- Buckets are generated: one definition, used by the live table, the backtest
-- table and the API. A stored copy would drift the moment a horizon is added.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'forecast_evaluations'
          AND column_name = 'horizon_bucket'
    ) THEN
        ALTER TABLE public.forecast_evaluations
            ADD COLUMN horizon_bucket text GENERATED ALWAYS AS (
                CASE
                    WHEN horizon_days IS NULL      THEN NULL
                    WHEN horizon_days <= 3         THEN '1-3'
                    WHEN horizon_days <= 7         THEN '4-7'
                    WHEN horizon_days <= 14        THEN '8-14'
                    WHEN horizon_days <= 30        THEN '15-30'
                    WHEN horizon_days <= 90        THEN '31-90'
                    WHEN horizon_days <= 180       THEN '91-180'
                    ELSE '180+'
                END) STORED;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_forecast_evaluations_bucket
    ON public.forecast_evaluations (horizon_bucket, forecast_for_date DESC);
CREATE INDEX IF NOT EXISTS idx_forecast_evaluations_commodity_date
    ON public.forecast_evaluations (commodity, forecast_for_date DESC);

-- Direction accuracy only counts rows we could actually judge (a gap day with
-- no origin observation is not a miss, it is an unjudged row).
CREATE OR REPLACE VIEW public.v_live_accuracy_by_horizon AS
SELECT horizon_bucket,
       count(*)                                             AS n,
       avg(pct_error)                                       AS mape,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY pct_error) AS median_ape,
       avg(signed_pct_error)                                AS bias,
       avg(CASE WHEN direction_correct THEN 1.0 ELSE 0.0 END)
           FILTER (WHERE direction_correct IS NOT NULL)     AS directional_accuracy,
       count(*) FILTER (WHERE direction_correct IS NULL)     AS unjudged,
       count(DISTINCT commodity)                            AS commodities,
       min(forecast_for_date)                               AS first_date,
       max(forecast_for_date)                               AS last_date
FROM public.forecast_evaluations
WHERE actual_price > 0
GROUP BY horizon_bucket;

CREATE OR REPLACE VIEW public.v_live_accuracy_by_model AS
SELECT coalesce(model_family, model) AS model_family,
       horizon_bucket,
       count(*)                                             AS n,
       avg(pct_error)                                       AS mape,
       avg(signed_pct_error)                                AS bias,
       avg(CASE WHEN direction_correct THEN 1.0 ELSE 0.0 END)
           FILTER (WHERE direction_correct IS NOT NULL)     AS directional_accuracy
FROM public.forecast_evaluations
WHERE actual_price > 0
GROUP BY 1, 2;

-- Live error next to the walk-forward benchmark for the same bucket. `lift` is
-- live MAPE relative to the backtest median: > 1 means live is worse.
CREATE OR REPLACE VIEW public.v_accuracy_lift AS
SELECT l.horizon_bucket,
       l.n                     AS live_rows,
       l.mape                  AS live_mape,
       l.median_ape            AS live_median_ape,
       b.pairs                 AS backtest_pairs,
       b.mape                  AS backtest_median_mape,
       CASE WHEN b.mape > 0 THEN l.mape / b.mape END AS live_vs_backtest_ratio
FROM public.v_live_accuracy_by_horizon l
LEFT JOIN (
    SELECT horizon_bucket, count(*) AS pairs, avg(mape) AS mape
    FROM (
        SELECT horizon_bucket, commodity, mandi, avg(mape) AS mape
        FROM public.horizon_selection
        GROUP BY 1, 2, 3
    ) per_pair
    GROUP BY 1
) b ON b.horizon_bucket = l.horizon_bucket;

-- What each pair's series looked like when the forecast was served: the engine
-- fix uses this to refuse forecasts on series it cannot see (gap_age_days) and
-- the API uses it to explain `insufficient_history`.
CREATE OR REPLACE VIEW public.v_evaluation_baseline AS
SELECT commodity, mandi, forecast_for_date, horizon_days, horizon_bucket,
       origin_date, origin_price, gap_age_days, model, model_family,
       forecast_price, actual_price, pct_error, signed_pct_error,
       direction_correct,
       CASE WHEN gap_age_days IS NULL      THEN 'no_origin_observation'
            WHEN gap_age_days > 30         THEN 'origin_too_stale'
            WHEN gap_age_days > 7          THEN 'origin_stale'
            ELSE 'fresh' END AS baseline_status
FROM public.forecast_evaluations;

INSERT INTO market_intel.schema_migrations (filename, notes)
VALUES ('023_evaluation_integrity.up.sql',
        'origin baseline, generated horizon buckets, accuracy views')
ON CONFLICT (filename) DO NOTHING;
