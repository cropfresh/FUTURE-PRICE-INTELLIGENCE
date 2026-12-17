-- 036_weather_futures_features.up.sql — REQ-17/18: weather cumulative-season
-- columns and the futures feature group on features.price_features, plus the
-- explicit NCDEX code -> commodity map the futures join reads.
--
-- Additive and idempotent: safe to re-run against a live database.
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/036_weather_futures_features.up.sql
\set ON_ERROR_STOP on
BEGIN;

ALTER TABLE features.price_features
    ADD COLUMN IF NOT EXISTS rain_cum_year_mm double precision,
    ADD COLUMN IF NOT EXISTS rain_cum_monsoon_mm double precision,
    ADD COLUMN IF NOT EXISTS rain_cum_anomaly_pct double precision,
    ADD COLUMN IF NOT EXISTS temp_cum_anomaly_c double precision,
    ADD COLUMN IF NOT EXISTS futures_present boolean,
    ADD COLUMN IF NOT EXISTS futures_last_price numeric,
    ADD COLUMN IF NOT EXISTS futures_days_to_expiry integer,
    ADD COLUMN IF NOT EXISTS futures_basis_pct double precision,
    ADD COLUMN IF NOT EXISTS futures_curve_slope_pct double precision;

-- Explicit futures -> commodity map (REQ-18). Only unambiguous NCDEX symbols
-- are seeded; an unmapped code stays unmapped and its commodity never borrows
-- another commodity's curve.
CREATE TABLE IF NOT EXISTS features.futures_commodity_map (
    market_symbol text PRIMARY KEY,
    commodity_name text NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_futures_commodity_map_name
    ON features.futures_commodity_map (commodity_name);

INSERT INTO features.futures_commodity_map (market_symbol, commodity_name) VALUES
    ('COTTON', 'Cotton'),
    ('CASTOR', 'Castor Seed'),
    ('BAJRA', 'Bajra (Pearl Millet/Cumbu)')
ON CONFLICT (market_symbol) DO NOTHING;

COMMIT;
