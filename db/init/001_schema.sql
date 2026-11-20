-- Future Price Intelligence — schema (Phase 0)
-- Applies on plain Postgres; hypertables are created when TimescaleDB is present.

DO $$
BEGIN
    CREATE EXTENSION IF NOT EXISTS timescaledb;
EXCEPTION WHEN OTHERS THEN
    NULL; -- plain Postgres: run without hypertables
END $$;

-- 0. Reference: commodities seen in the feed (full coverage, KA/AP/TN)
CREATE TABLE IF NOT EXISTS commodities (
    commodity     text PRIMARY KEY,
    first_seen    date NOT NULL DEFAULT CURRENT_DATE,
    last_seen     date NOT NULL DEFAULT CURRENT_DATE
);

-- 1. Reported mandi prices (historical + current) from data.gov.in
CREATE TABLE IF NOT EXISTS mandi_prices (
    commodity     text        NOT NULL,
    mandi         text        NOT NULL,
    state         text        NOT NULL,
    district      text,
    variety       text,
    grade         text,
    arrival_date  date        NOT NULL,
    min_price     numeric,
    max_price     numeric,
    modal_price   numeric,
    source        text        NOT NULL DEFAULT 'data.gov.in',
    ingested_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_mandi_prices
    ON mandi_prices (commodity, mandi, arrival_date, variety, grade);
CREATE INDEX IF NOT EXISTS ix_mandi_prices_state_date
    ON mandi_prices (state, arrival_date DESC);

-- 2. Exchange-traded futures contract prices (NCDEX bhavcopy)
CREATE TABLE IF NOT EXISTS futures_prices (
    commodity       text   NOT NULL,
    exchange        text   NOT NULL DEFAULT 'NCDEX',
    contract_expiry date   NOT NULL,
    price           numeric NOT NULL,
    trade_date      date   NOT NULL,
    source          text   NOT NULL DEFAULT 'NCDEX-bhavcopy'
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_futures_prices
    ON futures_prices (commodity, contract_expiry, trade_date);

-- 3. Model-generated forecasts
CREATE TABLE IF NOT EXISTS price_forecasts (
    commodity           text        NOT NULL,
    mandi               text        NOT NULL,
    forecast_for_date   date        NOT NULL,
    horizon_days        int         NOT NULL CHECK (horizon_days BETWEEN 1 AND 30),
    forecast_price      numeric     NOT NULL,
    ci_low              numeric,
    ci_high             numeric,
    model               text        NOT NULL,
    model_version       text,
    historical_accuracy numeric,
    generated_at        timestamptz NOT NULL DEFAULT now(),
    stale               boolean     NOT NULL DEFAULT false
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_price_forecasts
    ON price_forecasts (commodity, mandi, forecast_for_date, generated_at);

-- 4. Forecast vs actual evaluation
CREATE TABLE IF NOT EXISTS forecast_evaluations (
    commodity         text        NOT NULL,
    mandi             text        NOT NULL,
    forecast_for_date date        NOT NULL,
    forecast_price    numeric     NOT NULL,
    actual_price      numeric     NOT NULL,
    abs_error         numeric     NOT NULL,
    model             text        NOT NULL,
    evaluated_at      timestamptz NOT NULL DEFAULT now()
);

-- 5. ANGRAU AMIC bulletins (PDFs live in object storage)
CREATE TABLE IF NOT EXISTS amic_bulletins (
    bulletin_id      uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    s3_key           text NOT NULL,
    published_period text NOT NULL,
    crops_covered    text[] NOT NULL DEFAULT '{}',
    uploaded_by      text,
    uploaded_at      timestamptz NOT NULL DEFAULT now()
);

-- TimescaleDB hypertables (only when the extension is available)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        PERFORM create_hypertable('mandi_prices', 'arrival_date',
            chunk_time_interval => INTERVAL '1 year',
            migrate_data => true, if_not_exists => true);
        PERFORM create_hypertable('price_forecasts', 'forecast_for_date',
            chunk_time_interval => INTERVAL '1 year',
            migrate_data => true, if_not_exists => true);
    END IF;
END $$;
