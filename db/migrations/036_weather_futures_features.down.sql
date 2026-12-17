-- 036_weather_futures_features.down.sql — removes the ticket 2.3 columns and
-- the futures code map.
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/036_weather_futures_features.down.sql
\set ON_ERROR_STOP on
BEGIN;

DROP INDEX IF EXISTS features.idx_futures_commodity_map_name;
DROP TABLE IF EXISTS features.futures_commodity_map;

ALTER TABLE features.price_features
    DROP COLUMN IF EXISTS futures_curve_slope_pct,
    DROP COLUMN IF EXISTS futures_basis_pct,
    DROP COLUMN IF EXISTS futures_days_to_expiry,
    DROP COLUMN IF EXISTS futures_last_price,
    DROP COLUMN IF EXISTS futures_present,
    DROP COLUMN IF EXISTS temp_cum_anomaly_c,
    DROP COLUMN IF EXISTS rain_cum_anomaly_pct,
    DROP COLUMN IF EXISTS rain_cum_monsoon_mm,
    DROP COLUMN IF EXISTS rain_cum_year_mm;

DELETE FROM features.feature_metadata
 WHERE feature_name IN ('rain_cum_year_mm', 'rain_cum_monsoon_mm',
                        'rain_cum_anomaly_pct', 'temp_cum_anomaly_c',
                        'futures_present', 'futures_last_price',
                        'futures_days_to_expiry', 'futures_basis_pct',
                        'futures_curve_slope_pct');

COMMIT;
