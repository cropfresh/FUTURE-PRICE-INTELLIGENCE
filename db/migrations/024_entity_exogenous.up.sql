-- 024_entity_exogenous.up.sql — Phase B: entity hierarchy, seasonality and
-- time-indexed exogenous signals.
--
-- Design notes (why each table looks the way it does):
--
--   * Product hierarchy is group -> commodity -> variety -> grade. Storability
--     is a property of the GROUP, because a mandi reports "Rice", not "Rice,
--     parboiled, stored 4 months"; the horizon a forecast may claim has to be
--     decided from what the commodity *is*, not from what the row happens to
--     say.
--   * Geography is state -> district -> mandi -> mandi_geo. Coordinates are
--     optional: 6,085 of 6,618 markets have a geo match, and the missing ones
--     are recorded as `missing_coordinates` rather than dropped, so a state
--     with no coordinates is visible instead of silently absent.
--   * Every exogenous series is keyed by an observation date and carries a
--     `source` plus `ingested_at`. The model side joins with
--     `obs_date <= origin_date`; there is no "latest value" column anywhere,
--     which is what makes the leakage rule enforceable instead of aspirational.
--   * Arrivals stay nullable everywhere. `arrivals_present` counts rows where
--     an arrival was reported; no expression in this file turns NULL into 0.
--
-- Idempotent: IF NOT EXISTS / ON CONFLICT DO NOTHING / ON CONFLICT DO UPDATE.
\set ON_ERROR_STOP on

-- ---------------------------------------------------------------- product ---

CREATE TABLE IF NOT EXISTS market_intel.commodity_group (
    group_name       text PRIMARY KEY,
    storability      text NOT NULL CHECK (storability IN
                         ('storable', 'semi_storable', 'perishable',
                          'highly_perishable')),
    max_horizon_days integer NOT NULL CHECK (max_horizon_days BETWEEN 7 AND 180),
    is_tree_crop     boolean NOT NULL DEFAULT false,
    notes            text
);

INSERT INTO market_intel.commodity_group
       (group_name, storability, max_horizon_days, is_tree_crop, notes)
VALUES
  ('cereals',          'storable',         180, false,
   'Paddy/rice/wheat/coarse cereals: warehouse-holdable, 6-month horizon'),
  ('pulses',           'storable',         180, false,
   'Gram/arhar/urad/moong: dry, holdable, MSP-anchored'),
  ('oilseeds',         'storable',         180, false,
   'Groundnut/mustard/soyabean/copra: oil content stable over months'),
  ('tree_fruits',      'storable',         180, true,
   'Arecanut/cashew/coconut: harvested in windows, sold across the year'),
  ('fibre',            'storable',         120, false,
   'Cotton/jute: ginnable, stored, 4-month horizon'),
  ('spices_dry',       'semi_storable',     90, false,
   'Dry chillies/turmeric/coriander: storable but price-volatile'),
  ('pulses_green',     'perishable',        30, false,
   'Green peas/beans: short shelf life, no long horizon'),
  ('vegetables',       'perishable',        30, false,
   'Tomato/onion/potato family: high volatility, 30-day advisory ceiling'),
  ('leafy_vegetables', 'highly_perishable', 14, false,
   'Spinach/coriander leaf: 1-2 week shelf life'),
  ('fruits_fresh',     'perishable',        30, true,
   'Banana/mango/apple/grapes: ripening window caps the horizon'),
  ('livestock_fishery','highly_perishable', 14, false,
   'Fish/egg/poultry: daily clearance, no storage'),
  ('other',            'perishable',        30, false,
   'Unclassified: treated conservatively until someone classifies it')
ON CONFLICT (group_name) DO NOTHING;

CREATE TABLE IF NOT EXISTS market_intel.commodity_entity (
    commodity_id     integer PRIMARY KEY,
    commodity_name   text NOT NULL,
    group_name       text NOT NULL REFERENCES market_intel.commodity_group,
    storability      text NOT NULL,
    max_horizon_days integer NOT NULL,
    classified_by    text NOT NULL DEFAULT 'rule',
    updated_at       timestamptz NOT NULL DEFAULT now()
);

-- Deterministic classification driven by the existing market_intel.commodity_category
-- taxonomy (agmarknet-derived, which beats guessing from names), with keyword
-- overrides only where shelf life differs from the category default: leafy
-- greens inside "vegetable", and tree crops inside "fruit".
INSERT INTO market_intel.commodity_entity
       (commodity_id, commodity_name, group_name, storability,
        max_horizon_days, classified_by)
SELECT n.commodity_id, n.commodity_name, g.group_name, g.storability,
       g.max_horizon_days, n.classified_by
  FROM (
    SELECT c.commodity_id, c.commodity_name,
           CASE
             WHEN cc.category = 'vegetable' AND c.commodity_name ~* '(spinach|palak|methi|amaranth|drumstick leaf|curry leaf|leafy|saag)'
                  THEN 'leafy_vegetables'
             WHEN cc.category = 'vegetable' AND c.commodity_name ~* '(green peas|green gram)'
                  THEN 'pulses_green'
             WHEN cc.category = 'vegetable'
                  THEN 'vegetables'
             WHEN cc.category = 'fruit' AND c.commodity_name ~* '(arecanut|betelnut|cashew|coconut|copra)'
                  THEN 'tree_fruits'
             WHEN cc.category = 'fruit'
                  THEN 'fruits_fresh'
             WHEN cc.category = 'cereal'  THEN 'cereals'
             WHEN cc.category = 'pulse'   THEN 'pulses'
             WHEN cc.category = 'oilseed' THEN 'oilseeds'
             WHEN cc.category = 'spice'   THEN 'spices_dry'
             WHEN cc.category = 'flower'  THEN 'highly_perishable'
             WHEN c.commodity_name ~* '(fish|prawn|shrimp|egg|chicken|poultry|meat|goat|mutton|milk)'
                  THEN 'livestock_fishery'
             WHEN c.commodity_name ~* '(cotton|jute|hemp|silk|wool)'
                  THEN 'fibre'
             ELSE 'other'
           END AS group_name,
           CASE WHEN cc.category IS NULL THEN 'keyword' ELSE 'category' END
             AS classified_by
      FROM (SELECT commodity_id,
                   (array_agg(commodity_name ORDER BY n DESC))[1] AS commodity_name
              FROM (SELECT commodity_id, commodity_name, count(*) AS n
                      FROM market_intel.v_mandi_prices_clean
                     GROUP BY 1, 2) named
             GROUP BY 1) c
      LEFT JOIN market_intel.commodity_category cc USING (commodity_id)
  ) n
  JOIN market_intel.commodity_group g ON g.group_name = n.group_name
ON CONFLICT (commodity_id) DO UPDATE
   SET group_name = EXCLUDED.group_name,
       storability = EXCLUDED.storability,
       max_horizon_days = EXCLUDED.max_horizon_days,
       classified_by = EXCLUDED.classified_by,
       updated_at = now();

CREATE TABLE IF NOT EXISTS market_intel.variety_dim (
    variety_id   integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity_id integer NOT NULL,
    variety_std  text NOT NULL,
    UNIQUE (commodity_id, variety_std)
);

INSERT INTO market_intel.variety_dim (commodity_id, variety_std)
SELECT DISTINCT commodity_id, variety_std
  FROM market_intel.v_mandi_prices_clean
 WHERE variety_std IS NOT NULL
ON CONFLICT (commodity_id, variety_std) DO NOTHING;

CREATE TABLE IF NOT EXISTS market_intel.grade_dim (
    grade_id    integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    grade_std   text NOT NULL,
    grade_group text,
    UNIQUE (grade_std)
);

INSERT INTO market_intel.grade_dim (grade_std, grade_group)
SELECT DISTINCT grade_std, grade_group
  FROM market_intel.v_mandi_prices_clean
 WHERE grade_std IS NOT NULL
ON CONFLICT (grade_std) DO NOTHING;

-- -------------------------------------------------------------- geography ---

CREATE TABLE IF NOT EXISTS market_intel.geo_entity (
    market_id   integer PRIMARY KEY,
    state_name  text NOT NULL,
    district_name text,
    market_name text NOT NULL,
    lat         numeric(9, 6),
    lon         numeric(9, 6),
    elevation_m numeric(7, 1),
    geo_status  text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Coordinates come from public.mandi_geo, matched on market name. Elevation is
-- not sourced anywhere in this repo; it stays NULL and the status says so —
-- never 0, which would be a sea-level claim.
-- public.mandi_geo holds 232 normalized-name duplicates with differing
-- coordinates; a plain join would emit two rows per market_id and trip
-- "ON CONFLICT DO UPDATE cannot affect row a second time". One deterministic
-- coordinate per market instead: lowest (lat, lon) among the name matches.
INSERT INTO market_intel.geo_entity
       (market_id, state_name, district_name, market_name, lat, lon,
        elevation_m, geo_status)
SELECT a.market_id, a.state_name, NULL, a.raw_name,
       g.lat, g.lon, NULL,
       CASE WHEN g.lat IS NOT NULL AND g.lon IS NOT NULL
            THEN 'coordinated' ELSE 'missing_coordinates' END
  FROM (SELECT market_id,
               (array_agg(state_name ORDER BY n_rows DESC))[1] AS state_name,
               (array_agg(raw_name   ORDER BY n_rows DESC))[1] AS raw_name
          FROM market_intel.market_alias
         GROUP BY market_id) a
  LEFT JOIN LATERAL (
       SELECT mg.lat, mg.lon
         FROM public.mandi_geo mg
        WHERE upper(regexp_replace(mg.mandi, '[^A-Za-z]', '', 'g'))
            = upper(regexp_replace(a.raw_name, '[^A-Za-z]', '', 'g'))
        ORDER BY mg.lat NULLS LAST, mg.lon NULLS LAST
        LIMIT 1
  ) g ON true
ON CONFLICT (market_id) DO UPDATE
   SET lat = EXCLUDED.lat, lon = EXCLUDED.lon,
       geo_status = EXCLUDED.geo_status, updated_at = now();

-- ------------------------------------------------------------------ MSP ---

CREATE TABLE IF NOT EXISTS market_intel.msp_series (
    commodity       text NOT NULL,
    marketing_year  text NOT NULL,
    crop_season     text,
    msp_inr_qtl     numeric(12, 2) NOT NULL,
    effective_from  date NOT NULL,
    effective_to    date NOT NULL,
    source          text NOT NULL DEFAULT 'public.msp_prices',
    ingested_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (commodity, marketing_year)
);

-- India's marketing year for these crops runs April-March; the MSP is
-- announced before sowing and applies for the whole marketing year. Turning
-- the year label into a date range is what lets a model ask "what was the MSP
-- in force on this origin date" instead of "what is the newest MSP row".
INSERT INTO market_intel.msp_series
       (commodity, marketing_year, crop_season, msp_inr_qtl,
        effective_from, effective_to, source)
SELECT commodity, marketing_year, crop_season, msp_inr_qtl,
       make_date(
           split_part(marketing_year, '-', 1)::int, 4, 1),
       make_date(
           split_part(marketing_year, '-', 1)::int + 1, 3, 31),
       'public.msp_prices'
  FROM public.msp_prices
 WHERE marketing_year ~ '^[0-9]{4}-[0-9]{2}$'
ON CONFLICT (commodity, marketing_year) DO UPDATE
   SET msp_inr_qtl = EXCLUDED.msp_inr_qtl,
       effective_from = EXCLUDED.effective_from,
       effective_to = EXCLUDED.effective_to,
       crop_season = EXCLUDED.crop_season,
       ingested_at = now();

-- -------------------------------------------------------------- calendar ---

CREATE TABLE IF NOT EXISTS features.calendar_daily (
    feature_date      date PRIMARY KEY,
    iso_year          integer NOT NULL,
    iso_week          integer NOT NULL,
    month             integer NOT NULL,
    day_of_month      integer NOT NULL,
    day_of_week       integer NOT NULL,
    day_of_year       integer NOT NULL,
    quarter           integer NOT NULL,
    sin_week          numeric(9, 6) NOT NULL,
    cos_week          numeric(9, 6) NOT NULL,
    sin_year          numeric(9, 6) NOT NULL,
    cos_year          numeric(9, 6) NOT NULL,
    agri_season       text NOT NULL,
    is_kharif         boolean NOT NULL,
    is_rabi           boolean NOT NULL,
    is_zaid           boolean NOT NULL,
    festival_name     text,
    is_festival       boolean NOT NULL DEFAULT false,
    days_to_next_festival integer
);

-- Pure calendar: every column is a function of feature_date alone, so it is
-- available at any origin by construction. Festival flags come from the
-- curated features.festival_calendar, not from a holiday library.
WITH d AS (
    SELECT generate_series('2020-01-01'::date, '2027-12-31'::date,
                           interval '1 day')::date AS feature_date
), f AS (
    SELECT fest_date, min(festival) AS festival
      FROM features.festival_calendar
     GROUP BY fest_date
)
INSERT INTO features.calendar_daily
SELECT feature_date,
       extract(isoyear FROM feature_date)::int,
       extract(week FROM feature_date)::int,
       extract(month FROM feature_date)::int,
       extract(day FROM feature_date)::int,
       extract(isodow FROM feature_date)::int,
       extract(doy FROM feature_date)::int,
       extract(quarter FROM feature_date)::int,
       round(sin(2 * pi() * extract(week FROM feature_date) / 52.0)::numeric, 6),
       round(cos(2 * pi() * extract(week FROM feature_date) / 52.0)::numeric, 6),
       round(sin(2 * pi() * extract(doy FROM feature_date) / 365.25)::numeric, 6),
       round(cos(2 * pi() * extract(doy FROM feature_date) / 365.25)::numeric, 6),
       CASE WHEN extract(month FROM feature_date) IN (6, 7, 8, 9, 10) THEN 'kharif'
            WHEN extract(month FROM feature_date) IN (11, 12, 1, 2, 3) THEN 'rabi'
            ELSE 'zaid' END,
       extract(month FROM feature_date) IN (6, 7, 8, 9, 10),
       extract(month FROM feature_date) IN (11, 12, 1, 2, 3),
       extract(month FROM feature_date) IN (4, 5),
       f.festival,
       f.festival IS NOT NULL,
       (SELECT min(fest_date - d.feature_date)::int
          FROM features.festival_calendar fc
         WHERE fc.fest_date >= d.feature_date)
  FROM d LEFT JOIN f ON f.fest_date = d.feature_date
ON CONFLICT (feature_date) DO UPDATE
   SET festival_name = EXCLUDED.festival_name,
       is_festival = EXCLUDED.is_festival,
       days_to_next_festival = EXCLUDED.days_to_next_festival;

-- Regional crop-cycle windows, one row per commodity x state x season. Sowing
-- and harvest months come from features.crop_calendar where the repo has them
-- and from market_intel.crop_seasons for the five crops curated there.
CREATE TABLE IF NOT EXISTS market_intel.crop_cycle_window (
    commodity_name text NOT NULL,
    state_name     text,
    season         text NOT NULL,
    sowing_months  integer[],
    harvest_months integer[],
    peak_months    integer[],
    source         text NOT NULL,
    PRIMARY KEY (commodity_name, season, state_name)
);

-- Two curated sources, merged: features.crop_calendar carries state-resolved
-- windows (state_id -> public.state_master), market_intel.crop_seasons
-- national windows for five crops. The sentinel '(all)' marks the national
-- rows; PRIMARY KEY (commodity_name, season, state_name) cannot hold NULL.
INSERT INTO market_intel.crop_cycle_window
       (commodity_name, state_name, season, sowing_months, harvest_months,
        peak_months, source)
SELECT n.commodity_name, sm.state_name, cc.season,
       cc.sowing_months, cc.harvest_months, cc.peak_months,
       'features.crop_calendar'
  FROM features.crop_calendar cc
  JOIN public.state_master sm ON sm.state_id = cc.state_id
  JOIN (SELECT commodity_id,
               (array_agg(commodity_name ORDER BY n DESC))[1] AS commodity_name
          FROM (SELECT commodity_id, commodity_name, count(*) AS n
                  FROM market_intel.v_mandi_prices_clean
                 GROUP BY 1, 2) named
         GROUP BY 1) n ON n.commodity_id = cc.commodity_id
WHERE sm.state_name IS NOT NULL
ON CONFLICT (commodity_name, season, state_name) DO NOTHING;

INSERT INTO market_intel.crop_cycle_window
       (commodity_name, state_name, season, sowing_months, harvest_months,
        peak_months, source)
SELECT crop_name, '(all)', season_name,
       ARRAY[start_month], ARRAY[end_month], NULL,
       'market_intel.crop_seasons'
  FROM market_intel.crop_seasons
ON CONFLICT (commodity_name, season, state_name) DO NOTHING;

-- --------------------------------------------------------------- weather ---

CREATE TABLE IF NOT EXISTS features.weather_daily (
    region_type   text NOT NULL CHECK (region_type IN ('state', 'district')),
    region_name   text NOT NULL,
    obs_date      date NOT NULL,
    rainfall_mm   numeric(8, 2),
    temp_max_c    numeric(5, 2),
    temp_min_c    numeric(5, 2),
    source        text NOT NULL,
    ingested_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (region_type, region_name, obs_date)
);

CREATE INDEX IF NOT EXISTS idx_weather_daily_date
    ON features.weather_daily (obs_date);

-- Cumulative seasonal rainfall is derived, not stored: it must be computed up
-- to the origin date, and a stored cumulative would silently include days
-- after it.
CREATE OR REPLACE VIEW features.v_weather_seasonal AS
SELECT w.region_type, w.region_name, w.obs_date,
       sum(w.rainfall_mm) OVER (
           PARTITION BY w.region_type, w.region_name,
                        extract(year FROM w.obs_date)
           ORDER BY w.obs_date) AS rainfall_cum_year_mm,
       sum(w.rainfall_mm)
           FILTER (WHERE extract(month FROM w.obs_date) IN (6, 7, 8, 9)) OVER (
           PARTITION BY w.region_type, w.region_name,
                        (extract(year FROM w.obs_date)::int
                         + CASE WHEN extract(month FROM w.obs_date) >= 6
                                THEN 0 ELSE -1 END)::text
           ORDER BY w.obs_date
           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
           AS rainfall_cum_monsoon_mm
  FROM features.weather_daily w;

-- --------------------------------------------------------------- futures ---

CREATE TABLE IF NOT EXISTS features.futures_daily (
    commodity       text NOT NULL,
    trade_date      date NOT NULL,
    contract_expiry date,
    price           numeric(12, 2),
    days_to_expiry  integer,
    source          text NOT NULL,
    PRIMARY KEY (commodity, trade_date, contract_expiry)
);

INSERT INTO features.futures_daily
       (commodity, trade_date, contract_expiry, price, days_to_expiry, source)
SELECT commodity, trade_date, contract_expiry, price,
       CASE WHEN contract_expiry IS NOT NULL
            THEN contract_expiry - trade_date END,
       coalesce(source, 'public.futures_prices')
  FROM public.futures_prices
 WHERE trade_date IS NOT NULL
ON CONFLICT (commodity, trade_date, contract_expiry) DO UPDATE
   SET price = EXCLUDED.price, days_to_expiry = EXCLUDED.days_to_expiry;

-- ------------------------------------------------- Phase 1/2 aggregate -----

CREATE TABLE IF NOT EXISTS market_intel.daily_price_aggregate (
    market_id        integer NOT NULL,
    commodity_id     integer NOT NULL,
    price_date       date NOT NULL,
    observation_count integer NOT NULL,
    modal_min        numeric(12, 2),
    modal_median     numeric(12, 2),
    modal_max        numeric(12, 2),
    arrivals_sum     numeric(16, 3),
    arrivals_present integer NOT NULL,
    arrivals_missing integer NOT NULL,
    source_count     integer NOT NULL,
    PRIMARY KEY (market_id, commodity_id, price_date)
);

INSERT INTO market_intel.schema_migrations (filename, notes)
VALUES ('024_entity_exogenous.up.sql',
        'commodity/geo/calendar hierarchy, MSP/weather/futures series, aggregate')
ON CONFLICT (filename) DO NOTHING;
