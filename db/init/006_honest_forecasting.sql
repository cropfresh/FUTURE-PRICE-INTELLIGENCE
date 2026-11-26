-- Honest-evaluation upgrade (forecast-overhaul, 2026-11-25).
-- Additive only: no data is dropped or rewritten. Idempotent — safe to run again:
--   psql "$DATABASE_URL" -f db/init/006_honest_forecasting.sql

-- 1. Forecast metadata: provenance and evaluation status on every served row.
ALTER TABLE price_forecasts ADD COLUMN IF NOT EXISTS model_version text;
ALTER TABLE price_forecasts ADD COLUMN IF NOT EXISTS data_cutoff_date date;
ALTER TABLE price_forecasts ADD COLUMN IF NOT EXISTS aggregation_method text;
ALTER TABLE price_forecasts ADD COLUMN IF NOT EXISTS forecast_generated_at timestamptz;
ALTER TABLE price_forecasts ADD COLUMN IF NOT EXISTS evaluation_status text
    NOT NULL DEFAULT 'UNTESTED'
    CHECK (evaluation_status IN ('VALIDATED', 'NOT_RECOMMENDED', 'UNTESTED'));

-- Backfill existing rows: version is unknown for pre-upgrade forecasts.
UPDATE price_forecasts
SET forecast_generated_at = generated_at,
    evaluation_status = 'UNTESTED'
WHERE forecast_generated_at IS NULL;
-- 2. Signed errors + live-monitoring detail on evaluations.
ALTER TABLE forecast_evaluations ADD COLUMN IF NOT EXISTS signed_pct_error numeric;
ALTER TABLE forecast_evaluations ADD COLUMN IF NOT EXISTS pct_error numeric;
ALTER TABLE forecast_evaluations ADD COLUMN IF NOT EXISTS direction_correct boolean;
ALTER TABLE forecast_evaluations ADD COLUMN IF NOT EXISTS actual_arrival_date date;

-- 3. Model registry: one row per (model, version) with full provenance.
CREATE TABLE IF NOT EXISTS model_registry (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    model_name      text        NOT NULL,
    model_version   text        NOT NULL,
    training_period daterange,
    validation_period daterange,
    test_period     daterange,
    hyperparameters jsonb       NOT NULL DEFAULT '{}'::jsonb,
    features        jsonb       NOT NULL DEFAULT '[]'::jsonb,
    mape            numeric,
    naive_mape      numeric,
    status          text        NOT NULL DEFAULT 'experimental'
        CHECK (status IN ('experimental', 'validated', 'production_candidate', 'deprecated')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (model_name, model_version)
);

-- 4. View: only gate-passing forecasts, for public serving by default.
CREATE OR REPLACE VIEW validated_price_forecasts AS
SELECT pf.*
FROM price_forecasts pf
LEFT JOIN model_selection ms
  ON ms.commodity = pf.commodity AND ms.mandi = pf.mandi
WHERE pf.evaluation_status = 'VALIDATED'
  AND ms.holdout_mape IS NOT NULL
  AND ms.holdout_mape <= (
        -- keep the gate threshold in one place (engine.GATE_MAPE)
        SELECT 0.12);
