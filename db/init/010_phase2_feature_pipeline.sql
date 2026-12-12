-- Future Price Intelligence — Phase 2 (v2): leakage-safe feature store built
-- on the Phase 1 data foundation.
--
-- Supersedes the v1 layout of 008_feature_store.sql: the private dimension
-- and alias tables (features.dim_*, features.commodity_alias,
-- features.state_alias) duplicated the Phase 1 canonical vocabulary
-- (commodity_master / commodity_alias / mandi_master). v2 keys every table
-- to the Phase 1 masters and reads prices from
-- public.daily_mandi_price_aggregates, so there is exactly one canonical
-- commodity/mandi system. The v1 tables were derived data only (built from
-- the raw feed and mandi_geo) — raw data in mandi_prices is untouched.
--
-- Modelling grain: commodity + state + district + mandi + price_date.
-- Leakage contract: a feature row for price_date = T may read only source
-- rows with arrival_date <= T - 1 (AS_OF_LAG = 1, see
-- services/forecast/features/spec.py). Calendar features are pure functions
-- of T; festival, crop-calendar and geometry data are published in advance.

CREATE SCHEMA IF NOT EXISTS features;

-- ------------------------------------------------------------------
-- v1 (008) -> v2 migration. On a fresh database 008 runs first and creates
-- the old features.dim_* layout; the IF NOT EXISTS creates below would then
-- silently keep those v1 tables (including FKs to features.dim_mandi) and the
-- v2 build would insert public.mandi_master ids into a dim_mandi FK. Drop the
-- v1 tables only when the v1 marker (features.dim_mandi) exists; a v2
-- database never has it, so this is a no-op on an already-migrated DB.
-- The v1 tables held derived data only; raw mandi_prices is untouched.
-- ------------------------------------------------------------------
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'features' AND table_name = 'dim_mandi'
    ) THEN
        DROP TABLE IF EXISTS
            features.mandi_neighbours,
            features.price_features,
            features.crop_calendar,
            features.festival_calendar,
            features.feature_metadata,
            features.feature_runs,
            features.commodity_alias,
            features.state_alias,
            features.dim_mandi,
            features.dim_district,
            features.dim_state,
            features.dim_commodity
        CASCADE;
    END IF;
END $$;

-- Feature tables are PERMANENT: created once below (IF NOT EXISTS) and never
-- dropped by the build. Every build upserts into the live store
-- (ON CONFLICT DO UPDATE in features/build.py), so a rerun or an interrupted
-- build resumes where it stopped instead of restarting from row 0, and the
-- store persists on disk across restarts and rebuilds. Schema changes go
-- through an explicit migration script, not a drop-and-recreate here.

-- ------------------------------------------------------------------
-- Calendars (published in advance — no leakage)
-- ------------------------------------------------------------------

-- Month arrays make wrap-around seasons trivially safe (no BETWEEN bug).
-- state_id NULL = national default; a state-specific row wins over it.
CREATE TABLE IF NOT EXISTS features.crop_calendar (
    commodity_id      integer NOT NULL REFERENCES public.commodity_master,
    state_id          integer REFERENCES public.state_master,
    season            text    NOT NULL,
    sowing_months     integer[] NOT NULL,
    harvest_months    integer[] NOT NULL,
    marketing_months  integer[] NOT NULL,
    peak_months       integer[] NOT NULL DEFAULT '{}',
    notes             text,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (commodity_id, state_id, season)
);

CREATE TABLE IF NOT EXISTS features.festival_calendar (
    fest_date date    NOT NULL,
    festival  text    NOT NULL,
    scope     text    NOT NULL CHECK (scope IN ('national', 'state')),
    state_id  integer REFERENCES public.state_master,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE NULLS NOT DISTINCT (fest_date, festival, scope, state_id)
);
CREATE INDEX IF NOT EXISTS ix_festival_date ON features.festival_calendar (fest_date);

-- k-nearest mandis (k=5, <=150 km) from mandi_master geometry only.
CREATE TABLE IF NOT EXISTS features.mandi_neighbours (
    mandi_id     integer        NOT NULL REFERENCES public.mandi_master,
    neighbour_id integer        NOT NULL REFERENCES public.mandi_master,
    distance_km  numeric        NOT NULL,
    rank         smallint       NOT NULL,
    PRIMARY KEY (mandi_id, neighbour_id),
    CHECK (mandi_id <> neighbour_id)
);

-- ------------------------------------------------------------------
-- Feature table (one row per modelling key, generated only on observed
-- aggregate dates)
-- ------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS features.price_features (
    -- key (Phase 1 canonical ids)
    commodity_id integer NOT NULL REFERENCES public.commodity_master,
    state_id     integer NOT NULL REFERENCES public.state_master,
    district_id  integer NOT NULL REFERENCES public.district_master,
    mandi_id     integer NOT NULL REFERENCES public.mandi_master,
    price_date   date    NOT NULL,
    -- provenance
    feature_version text NOT NULL,
    generated_at    timestamptz NOT NULL DEFAULT now(),

    -- A. price history (per commodity + mandi, anchored at T-1)
    price_lag_1d  numeric, price_lag_2d  numeric,
    price_lag_3d  numeric, price_lag_7d  numeric,
    price_lag_14d numeric, price_lag_21d numeric,
    price_lag_30d numeric, price_lag_90d numeric,
    price_lag_365d numeric,
    last_known_price  numeric,
    days_since_last_obs integer,
    roll_mean_7d  numeric, roll_mean_14d  numeric,
    roll_mean_30d numeric, roll_mean_90d  numeric,
    roll_mean_365d numeric,
    roll_median_7d numeric, roll_median_14d numeric, roll_median_30d numeric,
    roll_std_7d  numeric, roll_std_30d  numeric, roll_std_90d numeric,
    roll_min_7d  numeric, roll_min_14d  numeric,
    roll_min_30d numeric, roll_min_90d  numeric, roll_min_365d numeric,
    roll_max_7d  numeric, roll_max_14d  numeric,
    roll_max_30d numeric, roll_max_90d  numeric, roll_max_365d numeric,
    obs_count_7d integer, obs_count_14d integer,
    obs_count_30d integer, obs_count_90d integer, obs_count_365d integer,
    price_change_pct_1d numeric, price_change_pct_7d numeric,
    price_change_pct_14d numeric, price_change_pct_30d numeric,
    momentum_7_30  numeric, momentum_14_30 numeric, momentum_30_90 numeric,
    obs_density_30d numeric,
    volatility_cv_7d numeric, volatility_cv_30d numeric,
    spread_pct_last numeric,

    -- A'. state-pooled (minimum unit = commodity + state)
    state_roll_mean_7d  numeric,
    state_roll_mean_30d numeric,
    state_obs_count_7d  integer,
    state_obs_count_30d integer,
    state_mandis_reporting_7d integer,
    state_ret_7d  numeric,
    state_ret_30d numeric,

    -- B. seasonality
    dow smallint, dom smallint, doy smallint, woy smallint,
    month smallint, quarter smallint,
    fin_year smallint, fin_month smallint,
    dow_mon boolean, dow_tue boolean, dow_wed boolean,
    dow_thu boolean, dow_fri boolean, dow_sat boolean, is_weekend boolean,
    fourier_sin_1 double precision, fourier_cos_1 double precision,
    fourier_sin_2 double precision, fourier_cos_2 double precision,
    is_sowing_season boolean, is_harvest_season boolean,
    is_marketing_window boolean, is_peak_window boolean,
    crop_calendar_known boolean,
    days_to_next_festival integer, days_since_prev_festival integer,
    is_national_festival_3d boolean, is_state_festival_3d boolean,
    festival_lead_7d boolean, festival_lag_7d boolean,

    -- C. arrivals (wired to daily_mandi_price_aggregates.arrival_quantity;
    -- NULL + missing flag while the feed carries no arrivals)
    arrivals_last numeric,
    arrivals_avg_7d numeric, arrivals_avg_30d numeric,
    arrivals_pct_change_7d numeric, arrivals_vol_30d numeric,
    arrivals_missing_7d boolean,

    -- D. weather (dormant until a source lands: NULL columns and flags;
    -- NULL = unknown, never known-clear)
    rain_7d_mm double precision, rain_30d_mm double precision,
    tmax_c double precision, tmin_c double precision,
    rh_mean_pct double precision,
    rain_growing_mm double precision, rain_harvest_mm double precision,
    extreme_rain_flag boolean, extreme_heat_flag boolean,

    -- E. location / neighbours
    region_cluster smallint,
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
CREATE INDEX IF NOT EXISTS ix_price_features_mandi_d
    ON features.price_features (mandi_id, price_date);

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
    last_run_id       bigint,
    updated_at        timestamptz NOT NULL DEFAULT now()
);

-- One row per build: scope, date range, row counts, feature version and the
-- per-column missingness summary computed after the build finishes.
CREATE TABLE IF NOT EXISTS features.feature_runs (
    run_id            bigserial PRIMARY KEY,
    started_at        timestamptz NOT NULL DEFAULT now(),
    finished_at       timestamptz,
    feature_version   text,
    params            jsonb       NOT NULL DEFAULT '{}'::jsonb,
    date_start        date,
    date_end          date,
    rows_written      bigint      NOT NULL DEFAULT 0,
    duplicates_skipped bigint     NOT NULL DEFAULT 0,
    feature_count     integer,
    chunk_count       integer,
    missingness       jsonb       NOT NULL DEFAULT '{}'::jsonb,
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
