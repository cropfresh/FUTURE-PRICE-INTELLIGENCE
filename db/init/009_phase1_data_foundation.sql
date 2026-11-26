-- Phase 1 — data foundation (FPI): master tables, data quality, daily aggregates.
-- Idempotent; additive only — raw data in mandi_prices is never modified.
-- Status rules (defaults; see docs/forecasting/PHASE_1_DATA_FOUNDATION.md):
--   active    = observation within 30 days of the global max arrival_date
--   stale     = pair last observation more than 30 days behind global max
--   outlier   = robust z (trailing 180-day window) > 6, MAD=0 fallback median +/-50%
--   dq score  = 100 - penalties (see app/phase1/dq.py WEIGHTS)

CREATE TABLE IF NOT EXISTS public.state_master (
    state_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_name  text NOT NULL,
    state_norm  text NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.district_master (
    district_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_id      integer NOT NULL REFERENCES public.state_master ON DELETE CASCADE,
    district_name text NOT NULL,
    district_norm text NOT NULL,
    UNIQUE (state_id, district_norm)
);

CREATE TABLE IF NOT EXISTS public.commodity_master (
    commodity_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity_name  text NOT NULL,
    commodity_norm  text NOT NULL UNIQUE,
    commodity_group text,
    unit            text NOT NULL DEFAULT 'Rs per Quint',
    curated         boolean NOT NULL DEFAULT false,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Raw feed spelling -> canonical commodity. One row per distinct raw string.
CREATE TABLE IF NOT EXISTS public.commodity_alias (
    raw_name     text PRIMARY KEY,
    commodity_id integer NOT NULL REFERENCES public.commodity_master ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.mandi_master (
    mandi_id            integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_id            integer NOT NULL REFERENCES public.state_master ON DELETE CASCADE,
    district_id         integer REFERENCES public.district_master ON DELETE SET NULL,
    mandi_name          text NOT NULL,
    mandi_norm          text NOT NULL,
    latitude            double precision,
    longitude           double precision,
    is_active           boolean NOT NULL DEFAULT false,
    geo_matched         boolean NOT NULL DEFAULT false,
    data_quality_status text NOT NULL DEFAULT 'unknown',  -- good | fair | poor | unknown
    UNIQUE (state_id, mandi_norm)
);

-- One row per (commodity, mandi) pair; rebuilt from raw data on every run.
CREATE TABLE IF NOT EXISTS public.commodity_mandi_data_quality (
    commodity_id           integer NOT NULL REFERENCES public.commodity_master ON DELETE CASCADE,
    mandi_id               integer NOT NULL REFERENCES public.mandi_master ON DELETE CASCADE,
    state_id               integer NOT NULL,
    first_date             date,
    last_date              date,
    total_observations     bigint NOT NULL DEFAULT 0,
    obs_days               integer NOT NULL DEFAULT 0,
    expected_days          integer NOT NULL DEFAULT 0,
    missing_day_pct        double precision NOT NULL DEFAULT 0,
    dup_groups             bigint NOT NULL DEFAULT 0,
    dup_rows               bigint NOT NULL DEFAULT 0,
    nonpositive_rows       bigint NOT NULL DEFAULT 0,
    missing_component_rows bigint NOT NULL DEFAULT 0,
    outlier_days           integer NOT NULL DEFAULT 0,
    unit_mismatch          boolean NOT NULL DEFAULT false,
    thin_history           boolean NOT NULL DEFAULT false,
    is_stale               boolean NOT NULL DEFAULT false,
    data_quality_score     double precision NOT NULL DEFAULT 0,
    checked_at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (commodity_id, mandi_id)
);

-- One row per (commodity, mandi, day); rebuilt from raw data on every run.
CREATE TABLE IF NOT EXISTS public.daily_mandi_price_aggregates (
    commodity_id       integer NOT NULL,
    state_id           integer NOT NULL,
    district_id        integer,
    mandi_id           integer NOT NULL,
    price_date         date NOT NULL,
    min_price          double precision,
    max_price          double precision,
    modal_price        double precision,   -- median of the day's modal_price values
    arrival_quantity   double precision,   -- NULL: source feed carries no arrivals
    observation_count  integer NOT NULL,
    data_quality_score double precision,   -- pair score from commodity_mandi_data_quality
    is_outlier         boolean NOT NULL DEFAULT false,
    is_stale           boolean NOT NULL DEFAULT false,  -- resumes a gap >= 7 days
    PRIMARY KEY (commodity_id, mandi_id, price_date)
);

CREATE INDEX IF NOT EXISTS idx_dmpa_state_commodity_date
    ON public.daily_mandi_price_aggregates (state_id, commodity_id, price_date);
CREATE INDEX IF NOT EXISTS idx_dmpa_price_date
    ON public.daily_mandi_price_aggregates (price_date);

-- Same normalization as app/phase1/normalize.py:normalize_name().
CREATE OR REPLACE FUNCTION public.fpi_norm(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT btrim(regexp_replace(regexp_replace(regexp_replace(regexp_replace(
        regexp_replace(regexp_replace(lower(COALESCE(t, '')), '\s+', ' ', 'g'),
        ' +\(', '(', 'g'), '\( +', '(', 'g'), ' +\)', ')', 'g'), '\) +', ')', 'g'),
        '([-,.])\1+', '\1', 'g'))
$$;
