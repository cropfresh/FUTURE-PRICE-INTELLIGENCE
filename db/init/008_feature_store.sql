-- Future Price Intelligence — Phase 2: leakage-safe feature store.
-- Applies on plain Postgres; the price_features hypertable is created when
-- TimescaleDB is present (same pattern as 001_schema.sql).
--
-- Modelling grain: commodity + state + district + mandi + price_date.
-- Leakage contract: a feature row for price_date = T may read only source
-- rows with arrival_date <= T - 1 (AS_OF_LAG = 1, see
-- services/forecast/features/spec.py). Calendar features are pure functions
-- of T; festival and crop calendars are published in advance.

CREATE SCHEMA IF NOT EXISTS features;

-- ------------------------------------------------------------------
-- Dimensions (seeded from mandi_geo + the price feed itself)
-- ------------------------------------------------------------------

-- Canonical commodity concepts. public.commodities is a curated subset:
-- the raw feed holds 386 strings of which ~207 have no curated entry
-- (livestock, flowers, minor millets). Concepts merge only punctuation /
-- spacing variants (safe merges); every raw string maps to one concept.
CREATE TABLE IF NOT EXISTS features.dim_commodity (
    commodity_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity_name text    NOT NULL,
    commodity_norm text    NOT NULL UNIQUE,
    curated        boolean NOT NULL DEFAULT false  -- name came from public.commodities
);

CREATE TABLE IF NOT EXISTS features.dim_state (
    state_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_name text    NOT NULL,
    state_norm text    NOT NULL UNIQUE,
    has_geo    boolean NOT NULL DEFAULT false  -- state present in mandi_geo
);

CREATE TABLE IF NOT EXISTS features.dim_district (
    district_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    district_name text    NOT NULL,
    district_norm text    NOT NULL,
    state_id      integer NOT NULL REFERENCES features.dim_state,
    UNIQUE (state_id, district_norm)
);

CREATE TABLE IF NOT EXISTS features.dim_mandi (
    mandi_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    mandi_name   text    NOT NULL,
    mandi_norm   text    NOT NULL,
    district_id  integer NOT NULL REFERENCES features.dim_district,
    lat          double precision,
    lon          double precision,
    UNIQUE (district_id, mandi_norm)
);
-- lat/lon come from mandi_geo when the mandi was geocoded; feed-backed
-- mandis keep NULL geometry and get no neighbour features (never guessed).

-- Raw-string alias tables. Any raw string present in mandi_prices but
-- missing here fails the build loudly (no silent row drop).
CREATE TABLE IF NOT EXISTS features.commodity_alias (
    raw_name     text    PRIMARY KEY,
    commodity_id integer NOT NULL REFERENCES features.dim_commodity
);

CREATE TABLE IF NOT EXISTS features.state_alias (
    raw_name text    PRIMARY KEY,
    state_id integer NOT NULL REFERENCES features.dim_state
);

-- ------------------------------------------------------------------
-- Calendars (published in advance — no leakage)
-- ------------------------------------------------------------------

-- Month arrays make wrap-around seasons trivially safe (no BETWEEN bug).
-- state_id NULL = national default; a state-specific row wins over it.
CREATE TABLE IF NOT EXISTS features.crop_calendar (
    commodity_id      integer NOT NULL REFERENCES features.dim_commodity,
    state_id          integer REFERENCES features.dim_state,
    season            text    NOT NULL,
    sowing_months     integer[] NOT NULL,
    harvest_months    integer[] NOT NULL,
    marketing_months  integer[] NOT NULL,
    notes             text,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (commodity_id, state_id, season)
);

CREATE TABLE IF NOT EXISTS features.festival_calendar (
    fest_date date    NOT NULL,
    festival  text    NOT NULL,
    scope     text    NOT NULL CHECK (scope IN ('national', 'state')),
    state_id  integer REFERENCES features.dim_state,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (fest_date, festival, scope, state_id)
);
CREATE INDEX IF NOT EXISTS ix_festival_date ON features.festival_calendar (fest_date);

-- k-nearest mandis (k=5, <=150 km) from dim_mandi geometry only.
CREATE TABLE IF NOT EXISTS features.mandi_neighbours (
    mandi_id     integer        NOT NULL REFERENCES features.dim_mandi,
    neighbour_id integer        NOT NULL REFERENCES features.dim_mandi,
    distance_km  numeric        NOT NULL,
    rank         smallint       NOT NULL,
    PRIMARY KEY (mandi_id, neighbour_id),
    CHECK (mandi_id <> neighbour_id)
);

-- ------------------------------------------------------------------
-- Feature table (one row per modelling key, generated only on observed
-- price dates)
-- ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS features.price_features (
    -- key
    commodity_id integer NOT NULL,
    state_id     integer NOT NULL,
    district_id  integer NOT NULL,
    mandi_id     integer NOT NULL,
    price_date   date    NOT NULL,
    -- provenance
    feature_version text NOT NULL,
    generated_at    timestamptz NOT NULL DEFAULT now(),

    -- A. price history (per commodity + mandi, anchored at T-1)
    price_lag_1d  numeric, price_lag_3d  numeric,
    price_lag_7d  numeric, price_lag_14d numeric,
    price_lag_30d numeric, price_lag_90d numeric,
    price_lag_365d numeric,
    last_known_price  numeric,
    days_since_last_obs integer,
    roll_mean_7d  numeric, roll_mean_14d  numeric,
    roll_mean_30d numeric, roll_mean_90d  numeric,
    roll_mean_365d numeric,
    roll_std_7d  numeric, roll_std_30d  numeric, roll_std_90d numeric,
    roll_min_7d  numeric, roll_min_14d  numeric,
    roll_min_30d numeric, roll_min_90d  numeric, roll_min_365d numeric,
    roll_max_7d  numeric, roll_max_14d  numeric,
    roll_max_30d numeric, roll_max_90d  numeric, roll_max_365d numeric,
    obs_count_7d integer, obs_count_14d integer,
    obs_count_30d integer, obs_count_90d integer, obs_count_365d integer,
    price_change_pct_1d numeric,
    price_change_pct_7d numeric,
    momentum_7_30  numeric, momentum_30_90 numeric,
    volatility_cv_7d numeric, volatility_cv_30d numeric,
    spread_pct_last numeric,

    -- A'. state-pooled (minimum unit = commodity + state)
    state_roll_mean_7d  numeric,
    state_roll_mean_30d numeric,
    state_obs_count_7d  integer,
    state_mandis_reporting_7d integer,

    -- B. seasonality
    dow smallint, dom smallint, doy smallint, woy smallint,
    month smallint, quarter smallint,
    fin_year smallint, fin_month smallint,
    fourier_sin_1 double precision, fourier_cos_1 double precision,
    fourier_sin_2 double precision, fourier_cos_2 double precision,
    is_sowing_season boolean, is_harvest_season boolean,
    is_marketing_window boolean, crop_calendar_known boolean,
    days_to_next_festival integer, days_since_prev_festival integer,
    is_national_festival_3d boolean, is_state_festival_3d boolean,

    -- C. arrivals (dormant until a source lands: NULL + missing flag)
    arrivals_last numeric,
    arrivals_avg_7d numeric, arrivals_avg_30d numeric,
    arrivals_pct_change_7d numeric, arrivals_vol_30d numeric,
    arrivals_missing_7d boolean,

    -- D. weather (dormant until a source lands: NULL columns and flags)
    rain_7d_mm double precision, rain_30d_mm double precision,
    tmax_c double precision, tmin_c double precision,
    rh_mean_pct double precision,
    extreme_rain_flag boolean, extreme_heat_flag boolean,

    -- E. location / neighbours
    nbr_price_mean_7d  numeric, nbr_price_mean_30d numeric,
    nbr_obs_count_7d   integer,

    -- F. market structure
    variety_last text, grade_last text,
    completeness_90d double precision,
    freshness_days integer,
    mandi_type text,

    PRIMARY KEY (commodity_id, state_id, district_id, mandi_id, price_date)
);

CREATE INDEX IF NOT EXISTS ix_price_features_cs_d
    ON features.price_features (commodity_id, state_id, price_date);

-- ------------------------------------------------------------------
-- Metadata + run log
-- ------------------------------------------------------------------

-- One row per feature column; written from spec.py (single source of truth).
CREATE TABLE IF NOT EXISTS features.feature_metadata (
    feature_name      text PRIMARY KEY,
    feature_group     text        NOT NULL,
    dtype             text        NOT NULL,
    definition        text        NOT NULL,
    window_expr       text,
    latest_input_date text        NOT NULL,
    null_policy       text        NOT NULL,
    feature_version   text        NOT NULL,
    updated_at        timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS features.feature_runs (
    run_id            bigserial PRIMARY KEY,
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    params            jsonb       NOT NULL DEFAULT '{}'::jsonb,
    rows_written      bigint      NOT NULL DEFAULT 0,
    duplicates_skipped bigint     NOT NULL DEFAULT 0,
    notes             text
);

-- TimescaleDB hypertable (only when the extension is available)
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'timescaledb') THEN
        PERFORM create_hypertable('features.price_features', 'price_date',
                                  if_not_exists => TRUE,
                                  migrate_data  => TRUE);
    END IF;
EXCEPTION WHEN OTHERS THEN
    NULL; -- plain Postgres: run without hypertables
END $$;
