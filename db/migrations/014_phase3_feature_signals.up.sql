-- 014 — Phase 3 (v3) feature-store signals and run provenance.
--
-- Adds the Phase 3 leakage-safe signals (2/21-day lags, rolling medians,
-- 14/30-day momentum, day-of-week dummies, peak-window and festival
-- lead/lag flags, observation density, state-level returns) and the
-- per-build provenance columns on features.feature_runs. Every statement
-- is ADD COLUMN IF NOT EXISTS, so this is safe on a fresh db/init install
-- (where 010 already carries the columns) and on a live database.
--
-- Apply with:
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
--     -f db/migrations/014_phase3_feature_signals.up.sql
-- build.py:ensure_schema() applies this file idempotently before every run.

\set ON_ERROR_STOP on

ALTER TABLE features.crop_calendar
    ADD COLUMN IF NOT EXISTS peak_months integer[] NOT NULL DEFAULT '{}';

ALTER TABLE features.feature_metadata
    ADD COLUMN IF NOT EXISTS last_run_id bigint;

ALTER TABLE features.feature_runs
    ADD COLUMN IF NOT EXISTS feature_version text,
    ADD COLUMN IF NOT EXISTS date_start date,
    ADD COLUMN IF NOT EXISTS date_end date,
    ADD COLUMN IF NOT EXISTS feature_count integer,
    ADD COLUMN IF NOT EXISTS chunk_count integer,
    ADD COLUMN IF NOT EXISTS missingness jsonb NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE features.price_features
    ADD COLUMN IF NOT EXISTS price_lag_2d numeric,
    ADD COLUMN IF NOT EXISTS price_lag_21d numeric,
    ADD COLUMN IF NOT EXISTS roll_median_7d numeric,
    ADD COLUMN IF NOT EXISTS roll_median_14d numeric,
    ADD COLUMN IF NOT EXISTS roll_median_30d numeric,
    ADD COLUMN IF NOT EXISTS price_change_pct_14d numeric,
    ADD COLUMN IF NOT EXISTS price_change_pct_30d numeric,
    ADD COLUMN IF NOT EXISTS momentum_14_30 numeric,
    ADD COLUMN IF NOT EXISTS obs_density_30d numeric,
    ADD COLUMN IF NOT EXISTS state_obs_count_30d integer,
    ADD COLUMN IF NOT EXISTS state_ret_7d numeric,
    ADD COLUMN IF NOT EXISTS state_ret_30d numeric,
    ADD COLUMN IF NOT EXISTS dow_mon boolean,
    ADD COLUMN IF NOT EXISTS dow_tue boolean,
    ADD COLUMN IF NOT EXISTS dow_wed boolean,
    ADD COLUMN IF NOT EXISTS dow_thu boolean,
    ADD COLUMN IF NOT EXISTS dow_fri boolean,
    ADD COLUMN IF NOT EXISTS dow_sat boolean,
    ADD COLUMN IF NOT EXISTS is_weekend boolean,
    ADD COLUMN IF NOT EXISTS is_peak_window boolean,
    ADD COLUMN IF NOT EXISTS festival_lead_7d boolean,
    ADD COLUMN IF NOT EXISTS festival_lag_7d boolean;

-- Feature metadata rows are rewritten from spec.py on every build; the
-- version stamp plus last_run_id is what ties definitions to a build.
UPDATE features.feature_metadata
   SET feature_version = 'v3'
 WHERE feature_version = 'v2';
