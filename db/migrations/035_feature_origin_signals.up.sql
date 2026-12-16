-- 035_feature_origin_signals.up.sql — REQ-14/15/16: origin-anchored calendar,
-- gap-age, arrivals-presence and MSP features on features.price_features.
--
-- What: adds the columns declared in services/forecast/features/spec.py for
--       ticket 2.2 (story-calendar-arrivals-msp).
-- Why:  the feature build (services/forecast/features/build.py) writes these
--       columns; feature_metadata is regenerated from the spec on every build.
-- Idempotent: ADD COLUMN IF NOT EXISTS.
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/035_feature_origin_signals.up.sql
\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE features.price_features
    ADD COLUMN IF NOT EXISTS days_to_month_end smallint,
    ADD COLUMN IF NOT EXISTS gap_age_days integer,
    ADD COLUMN IF NOT EXISTS arrivals_present boolean,
    ADD COLUMN IF NOT EXISTS msp_floor_inr_qtl numeric,
    ADD COLUMN IF NOT EXISTS price_to_msp_ratio numeric;

COMMIT;
