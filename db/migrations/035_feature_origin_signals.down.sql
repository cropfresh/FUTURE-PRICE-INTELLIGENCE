-- 035_feature_origin_signals.down.sql — removes the ticket 2.2 feature columns.
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/035_feature_origin_signals.down.sql
\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE features.price_features
    DROP COLUMN IF EXISTS days_to_month_end,
    DROP COLUMN IF EXISTS gap_age_days,
    DROP COLUMN IF EXISTS arrivals_present,
    DROP COLUMN IF EXISTS msp_floor_inr_qtl,
    DROP COLUMN IF EXISTS price_to_msp_ratio;

DELETE FROM features.feature_metadata
 WHERE feature_name IN ('days_to_month_end', 'gap_age_days', 'arrivals_present',
                        'msp_floor_inr_qtl', 'price_to_msp_ratio');

COMMIT;
