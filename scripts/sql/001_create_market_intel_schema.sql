-- CropFresh Market Intelligence — permanent forecast-ready mandi price schema.
-- Canonical analysis store: market_intel.mandi_prices holds district-level rows
-- straight from the source parquets (finer unique key than public.mandi_prices,
-- which stays untouched as the ingestion/service table).
-- Idempotent: safe to re-run.

CREATE SCHEMA IF NOT EXISTS market_intel;

CREATE TABLE IF NOT EXISTS market_intel.mandi_prices (
    id                   BIGSERIAL PRIMARY KEY,
    state_name           TEXT,
    district_name        TEXT,
    market_name          TEXT,
    commodity_name       TEXT,
    variety              TEXT,
    grade                TEXT,
    arrival_date         DATE NOT NULL,
    min_price            NUMERIC(12,2),
    max_price            NUMERIC(12,2),
    modal_price          NUMERIC(12,2),
    arrivals_tonnes      NUMERIC(14,3),
    source_file          TEXT,
    loaded_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_mandi_price_record UNIQUE (
        state_name, district_name, market_name, commodity_name,
        variety, grade, arrival_date, source_file
    )
);

CREATE INDEX IF NOT EXISTS idx_mandi_prices_date
ON market_intel.mandi_prices (arrival_date);

CREATE INDEX IF NOT EXISTS idx_mandi_prices_commodity_date
ON market_intel.mandi_prices (commodity_name, arrival_date);

CREATE INDEX IF NOT EXISTS idx_mandi_prices_market_date
ON market_intel.mandi_prices (market_name, arrival_date);

CREATE INDEX IF NOT EXISTS idx_mandi_prices_state_district_date
ON market_intel.mandi_prices (state_name, district_name, arrival_date);

CREATE INDEX IF NOT EXISTS idx_mandi_prices_commodity_market_date
ON market_intel.mandi_prices (commodity_name, market_name, arrival_date);

-- ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.crop_seasons (
    season_id       SERIAL PRIMARY KEY,
    crop_name       TEXT NOT NULL,
    season_name     TEXT NOT NULL,
    start_month     SMALLINT NOT NULL,
    end_month       SMALLINT NOT NULL,
    notes           TEXT,
    CONSTRAINT uq_crop_season UNIQUE (crop_name, season_name)
);

INSERT INTO market_intel.crop_seasons
(crop_name, season_name, start_month, end_month, notes)
VALUES
('Tomato', 'Kharif', 6, 9, 'Adjust by district, market, and variety'),
('Tomato', 'Rabi', 10, 2, 'Adjust by district, market, and variety'),
('Onion', 'Kharif', 6, 9, 'Adjust by district, market, and variety'),
('Onion', 'Rabi', 10, 3, 'Adjust by district, market, and variety'),
('Potato', 'Rabi', 10, 3, 'Major Indian potato season')
ON CONFLICT DO NOTHING;

-- ------------------------------------------------------------------

CREATE OR REPLACE VIEW market_intel.v_mandi_daily_prices AS
SELECT
    arrival_date,
    state_name,
    district_name,
    market_name,
    commodity_name,
    variety,
    grade,
    avg(modal_price) FILTER (WHERE modal_price > 0) AS avg_modal_price,
    min(min_price) FILTER (WHERE min_price > 0) AS min_price,
    max(max_price) FILTER (WHERE max_price > 0) AS max_price,
    sum(arrivals_tonnes) FILTER (WHERE arrivals_tonnes > 0) AS total_arrivals_tonnes,
    count(*) AS record_count
FROM market_intel.mandi_prices
GROUP BY
    arrival_date,
    state_name,
    district_name,
    market_name,
    commodity_name,
    variety,
    grade;

CREATE OR REPLACE VIEW market_intel.v_mandi_monthly_prices AS
SELECT
    date_trunc('month', arrival_date)::date AS month_start,
    state_name,
    district_name,
    market_name,
    commodity_name,
    variety,
    grade,
    avg(avg_modal_price) AS avg_modal_price,
    min(min_price) AS min_price,
    max(max_price) AS max_price,
    sum(total_arrivals_tonnes) AS total_arrivals_tonnes,
    sum(record_count) AS record_count
FROM market_intel.v_mandi_daily_prices
GROUP BY
    month_start,
    state_name,
    district_name,
    market_name,
    commodity_name,
    variety,
    grade;

-- NOTE: deviation from the spec SQL. The literal
--   EXTRACT(MONTH FROM p.month_start) BETWEEN s.start_month AND s.end_month
-- can never match a wrap-around season (Rabi Oct-Feb: BETWEEN 10 AND 2 is
-- false for Nov-Feb), silently dropping those months from the seasonal view.
-- Wrap-around seasons are matched explicitly below.
CREATE OR REPLACE VIEW market_intel.v_mandi_seasonal_prices AS
SELECT
    p.*,
    s.season_name,
    s.start_month,
    s.end_month
FROM market_intel.v_mandi_monthly_prices p
LEFT JOIN market_intel.crop_seasons s
  ON lower(p.commodity_name) = lower(s.crop_name)
 AND (
       (s.start_month <= s.end_month
        AND EXTRACT(MONTH FROM p.month_start) BETWEEN s.start_month AND s.end_month)
    OR (s.start_month > s.end_month
        AND (EXTRACT(MONTH FROM p.month_start) >= s.start_month
          OR EXTRACT(MONTH FROM p.month_start) <= s.end_month))
     );
