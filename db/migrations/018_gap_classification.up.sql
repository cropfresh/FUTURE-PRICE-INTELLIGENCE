-- 018 — Phase 2 follow-up: evidence-based gap classification, the
-- commodity x mandi data-quality mart, and district-safe geo links.
--
-- 017 shipped a classifier whose only evidence source was a year-granular
-- backfill calendar: every day 2020-01-01..2026-12-31 counted as "asked", so
-- ingest_gap could never fire and a stalled pipeline looked exactly like a
-- source that published nothing. This migration makes the evidence
-- day-granular and three-tiered, records the known source-side absences in a
-- curated table, and exposes one view (v_gap_day_class) that both the build
-- script and the tests classify against.
--
-- Nothing here deletes or rewrites a price row.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/018_gap_classification.up.sql
\set ON_ERROR_STOP on

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Curated registry of source-side absences
-- ---------------------------------------------------------------------------
-- A day listed here has evidence that the source itself had nothing to give.
-- Everything not listed and not covered by a successful attempt stays
-- ingest_gap: the pipeline's own stall until someone produces that evidence.

CREATE TABLE IF NOT EXISTS market_intel.known_upstream_gaps (
    gap_id     bigserial PRIMARY KEY,
    gap_start  date NOT NULL,
    gap_end    date NOT NULL,
    source     text NOT NULL,
    reason     text NOT NULL,
    evidence   text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (gap_end >= gap_start),
    UNIQUE (gap_start, gap_end, source)
);

INSERT INTO market_intel.known_upstream_gaps
       (gap_start, gap_end, source, reason, evidence)
VALUES
    (DATE '2025-11-07', DATE '2025-11-28', 'data.gov.in',
     'source archive gap',
     '22 consecutive calendar days with zero rows across all 120,911 series '
     'while the neighbouring days carry 5,000-8,000 rows; the 2025 archive '
     'backfill (public.backfill_mi_state year 2025, rows_done 5,827,604) covers '
     'the whole year, so the days were requested and came back empty.'),
    (DATE '2026-04-22', DATE '2026-11-25', 'data.gov.in',
     'post-2026-04-21 archive discontinuity',
     'the 2026 archive backfill reached 2026-04-21 (public.backfill_mi_state '
     'year 2026, updated_at 2026-11-25) and the source keeps only the current '
     'daily snapshot, so 2026-04-22..2026-11-25 was requested by the ok runs in '
     'market_intel.daily_import_log (run_id 3, 4, 5) and returned no rows for '
     'these dates. The window stops at the last successful run: later holes are '
     'left to the classifier as ingest_gap.')
ON CONFLICT (gap_start, gap_end, source) DO NOTHING;

-- ---------------------------------------------------------------------------
-- 2. Feed coverage: only attempts that finished successfully, never the future
-- ---------------------------------------------------------------------------
-- A run still marked 'running' (daily_import_log run_id 2 has no finished_at)
-- proves nothing, and an in-progress year backfill cannot vouch for days after
-- the date it last advanced to.

CREATE OR REPLACE VIEW market_intel.v_feed_coverage AS
WITH attempts AS (
    SELECT gs::date AS day,
           'live_run:' || l.run_id::text AS source
      FROM market_intel.daily_import_log l,
           generate_series(l.date_from::timestamp, l.date_to::timestamp,
                           interval '1 day') gs
     WHERE l.date_from IS NOT NULL AND l.date_to IS NOT NULL
       AND l.status = 'ok' AND l.finished_at IS NOT NULL
    UNION ALL
    SELECT gs::date,
           'feed_run:' || coalesce(s.phase, '') || ':' || coalesce(s.unit, '')
      FROM market_intel.daily_import_state s,
           generate_series(s.range_start::timestamp, s.range_end::timestamp,
                           interval '1 day') gs
     WHERE s.range_start IS NOT NULL AND s.range_end IS NOT NULL
       AND s.status IN ('ok', 'done')
    UNION ALL
    SELECT gs::date, 'backfill_hf:' || b.year
      FROM public.backfill_hf_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           least(make_date(b.year, 12, 31),
                                 b.updated_at::date)::timestamp,
                           interval '1 day') gs
    UNION ALL
    SELECT gs::date, 'backfill_mi:' || b.year
      FROM public.backfill_mi_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           least(make_date(b.year, 12, 31),
                                 b.updated_at::date)::timestamp,
                           interval '1 day') gs
)
SELECT day,
       true AS covered,
       min(source) AS coverage_source
  FROM attempts
 WHERE day <= current_date
 GROUP BY day;

COMMENT ON VIEW market_intel.v_feed_coverage IS
    'Days a successful ingestion attempt asked the source for. Live runs need '
    'status ok and a finished_at; a year backfill covers its year only up to '
    'the day it last advanced. Future days are never covered.';

-- ---------------------------------------------------------------------------
-- 3. The single definition of a gap day's class
-- ---------------------------------------------------------------------------
-- Evidence tiers, strongest first:
--   feed_live:*        another series has rows that day -> the feed was up and
--                      this series simply was not reported: upstream
--   known_upstream:*   curated source absence (table above): upstream
--   feed_covered:*     a successful attempt asked and got nothing: upstream
--   no_request_evidence  nobody can show the source was asked: ingest

CREATE OR REPLACE VIEW market_intel.v_gap_day_class AS
WITH span AS (
    SELECT min(arrival_date) AS first_day, max(arrival_date) AS last_day
      FROM market_intel.mandi_prices
), days AS (
    SELECT gs::date AS day
      FROM span,
           generate_series(span.first_day::timestamp, span.last_day::timestamp,
                           interval '1 day') AS gs
), observed AS (
    SELECT arrival_date AS day, count(*) AS rows_that_day
      FROM market_intel.mandi_prices
     GROUP BY 1
), curated AS (
    SELECT DISTINCT gs::date AS day, k.source
      FROM market_intel.known_upstream_gaps k,
           generate_series(k.gap_start::timestamp, k.gap_end::timestamp,
                           interval '1 day') AS gs
)
SELECT d.day,
       CASE WHEN o.day IS NOT NULL THEN 'upstream_gap'
            WHEN c.day IS NOT NULL THEN 'upstream_gap'
            WHEN cov.covered THEN 'upstream_gap'
            ELSE 'ingest_gap' END AS gap_class,
       CASE WHEN o.day IS NOT NULL THEN 'feed_live:' || o.rows_that_day || '_rows'
            WHEN c.day IS NOT NULL THEN 'known_upstream:' || c.source
            WHEN cov.covered THEN 'feed_covered:' || cov.coverage_source
            ELSE 'no_request_evidence' END AS evidence
  FROM days d
  LEFT JOIN observed o ON o.day = d.day
  LEFT JOIN curated c ON c.day = d.day
  LEFT JOIN market_intel.v_feed_coverage cov ON cov.day = d.day;

COMMENT ON VIEW market_intel.v_gap_day_class IS
    'One row per calendar day between the first and last observation, with the '
    'gap class and the evidence that produced it. calendar_gaps is derived '
    'from this view; no gap class is ever computed anywhere else.';

-- ---------------------------------------------------------------------------
-- 4. commodity x mandi data-quality mart
-- ---------------------------------------------------------------------------
-- Row counts, the active date span, the missing-arrivals rate and the
-- price-outlier flags per (state, district, market, commodity). Outliers reuse
-- market_intel.price_quarantine ('price_spike') so there is one definition of
-- an outlier in the module. Rebuilt by
-- market_intel.refresh_commodity_mandi_data_quality() from phase2_build.py.

CREATE TABLE IF NOT EXISTS market_intel.commodity_mandi_data_quality (
    state_name             text NOT NULL,
    district_name          text NOT NULL,
    market_name            text NOT NULL,
    commodity_name         text NOT NULL,
    row_count              bigint NOT NULL,
    first_date             date NOT NULL,
    last_date              date NOT NULL,
    active_days            integer NOT NULL,
    missing_arrivals_rows  bigint NOT NULL,
    missing_arrivals_pct   numeric(5, 2),
    outlier_rows           bigint NOT NULL,
    outlier_pct            numeric(5, 2),
    run_id                 text,
    computed_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (state_name, district_name, market_name, commodity_name)
);

CREATE INDEX IF NOT EXISTS idx_cmdq_outlier_rate
    ON market_intel.commodity_mandi_data_quality (outlier_pct DESC NULLS LAST);
CREATE INDEX IF NOT EXISTS idx_cmdq_staleness
    ON market_intel.commodity_mandi_data_quality (last_date);

CREATE OR REPLACE FUNCTION market_intel.refresh_commodity_mandi_data_quality(
    p_run_id text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql
AS $$
DECLARE
    n bigint;
BEGIN
    TRUNCATE market_intel.commodity_mandi_data_quality;
    INSERT INTO market_intel.commodity_mandi_data_quality
           (state_name, district_name, market_name, commodity_name,
            row_count, first_date, last_date, active_days,
            missing_arrivals_rows, missing_arrivals_pct,
            outlier_rows, outlier_pct, run_id, computed_at)
    SELECT p.state_name, p.district_name, p.market_name, p.commodity_name,
           count(*)::bigint,
           min(p.arrival_date),
           max(p.arrival_date),
           count(DISTINCT p.arrival_date)::integer,
           count(*) FILTER (WHERE p.arrivals_tonnes IS NULL)::bigint,
           round(100.0 * count(*) FILTER (WHERE p.arrivals_tonnes IS NULL)
                 / count(*), 2),
           count(q.row_id)::bigint,
           round(100.0 * count(q.row_id) / count(*), 2),
           p_run_id,
           now()
      FROM market_intel.mandi_prices p
      LEFT JOIN market_intel.price_quarantine q
             ON q.row_id = p.id AND q.reason = 'price_spike'
     GROUP BY p.state_name, p.district_name, p.market_name, p.commodity_name;
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END;
$$;

COMMENT ON FUNCTION market_intel.refresh_commodity_mandi_data_quality(text) IS
    'Idempotent rebuild of commodity_mandi_data_quality; returns the series '
    'count. Reads mandi_prices and price_quarantine, writes only the mart.';

-- ---------------------------------------------------------------------------
-- 5. Write-time enforcement for district and mandi names
-- ---------------------------------------------------------------------------
-- 017 canonicalized commodity and state on write but left district and mandi
-- raw, so one mandi could arrive under two spellings and split its series.
-- public.location_alias (691 districts, 7,415 mandis) already holds those
-- mappings; the trigger now applies them too and keeps arrivals 0 -> NULL.

CREATE OR REPLACE FUNCTION market_intel.fpi_normalize_prices()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    v_raw_commodity text := NEW.commodity_name;
    v_raw_state     text := NEW.state_name;
BEGIN
    NEW.state_name     := public.fpi_canonical_state(NEW.state_name);
    NEW.district_name  := public.fpi_canonical_location('district', NEW.state_name,
                                                        NEW.district_name);
    NEW.market_name    := public.fpi_canonical_location('market', NEW.state_name,
                                                        NEW.market_name);
    NEW.commodity_name := public.fpi_canonical_commodity(NEW.commodity_name);
    NEW.arrivals_tonnes := NULLIF(NEW.arrivals_tonnes, 0);

    IF TG_OP = 'INSERT' THEN
        IF v_raw_commodity IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.commodity_alias ca
                 WHERE ca.norm_key = public.fpi_norm(v_raw_commodity)) THEN
            INSERT INTO market_intel.name_quarantine AS nq
                   (kind, raw_name, norm_key, occurrences)
            VALUES ('commodity', v_raw_commodity, public.fpi_norm(v_raw_commodity), 1)
            ON CONFLICT (kind, raw_name) DO UPDATE
                   SET last_seen = now(), occurrences = nq.occurrences + 1;
        END IF;
        IF v_raw_state IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.state_alias sa
                 WHERE sa.norm_key = public.fpi_norm(v_raw_state)) THEN
            INSERT INTO market_intel.name_quarantine AS nq
                   (kind, raw_name, norm_key, occurrences)
            VALUES ('state', v_raw_state, public.fpi_norm(v_raw_state), 1)
            ON CONFLICT (kind, raw_name) DO UPDATE
                   SET last_seen = now(), occurrences = nq.occurrences + 1;
        END IF;
    END IF;

    RETURN NEW;
END $function$;

COMMENT ON FUNCTION market_intel.fpi_normalize_prices() IS
    'Canonicalizes commodity, state, district and mandi names on every write '
    'from the alias layers, and stores a missing arrival count as NULL, never 0.';

COMMIT;
