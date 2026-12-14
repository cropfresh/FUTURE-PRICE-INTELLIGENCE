-- 026 — the horizon bucket follows the true lead, not the requested horizon
--
-- 023 generated forecast_evaluations.horizon_bucket from horizon_days, the
-- window offset a run asked for. A run issued 14 days back that only reached
-- a market two days stale scores at lead 2 but was bucketed 8-14, so every
-- bucket average mixed forecasts of unlike difficulty. Story 1.1 (REQ-01)
-- requires the lead the row actually scored at: forecast_for_date minus the
-- issuing run's data_cutoff_date, which 025 stores as lead_days.
--
-- One definition survives: this expression. v_live_accuracy_by_horizon groups
-- by the column it produces, and the labels below are the set that view
-- already publishes. Lead 0 (a nowcast) gets its own bucket instead of being
-- averaged into 1-3.
--
-- SET EXPRESSION rewrites the column in place, so the index
-- idx_forecast_evaluations_bucket and the views v_evaluation_baseline and
-- v_live_accuracy_by_model survive. It needs PostgreSQL 17+; the dev cluster
-- and the cloud image are 18.7.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/026_evaluation_bucket_from_lead.up.sql
\set ON_ERROR_STOP on

BEGIN;

DO $$
BEGIN
    IF current_setting('server_version_num')::int < 170000 THEN
        RAISE EXCEPTION
            'migration 026 needs PostgreSQL 17+ for ALTER COLUMN ... SET EXPRESSION; this server is %',
            current_setting('server_version');
    END IF;
END
$$;

ALTER TABLE public.forecast_evaluations
    ALTER COLUMN horizon_bucket SET EXPRESSION AS (
        CASE
            WHEN lead_days IS NULL THEN NULL
            WHEN lead_days <= 0 THEN '0'
            WHEN lead_days <= 3 THEN '1-3'
            WHEN lead_days <= 7 THEN '4-7'
            WHEN lead_days <= 14 THEN '8-14'
            WHEN lead_days <= 30 THEN '15-30'
            ELSE '31+'
        END
    );

-- OKR-2: the share of scored rows carrying all four fields, one row per daily
-- run, so the measure moves over time instead of being recomputed by hand.
CREATE TABLE IF NOT EXISTS market_intel.evaluation_quality_log (
    run_id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    recorded_at    timestamptz NOT NULL DEFAULT now(),
    scored_rows    integer     NOT NULL,
    with_pct_error integer     NOT NULL,
    with_bias      integer     NOT NULL,
    with_direction integer     NOT NULL,
    with_bucket    integer     NOT NULL,
    all_four       integer     NOT NULL,
    all_four_share numeric(5, 4) NOT NULL,
    CONSTRAINT evaluation_quality_counts_sane CHECK (
        all_four <= least(with_pct_error, with_bias, with_direction, with_bucket)
        AND least(with_pct_error, with_bias, with_direction, with_bucket)
            <= scored_rows),
    CONSTRAINT evaluation_quality_share_range CHECK (all_four_share BETWEEN 0 AND 1)
);

COMMENT ON TABLE market_intel.evaluation_quality_log IS
    'OKR-2 (story 1.1): per-run share of scored forecasts carrying percent error, signed bias, direction and bucket.';

COMMIT;
