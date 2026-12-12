-- 018 down: drop the curated gap registry, the day-class view and the quality
-- mart, and restore the 017 coverage view.
\set ON_ERROR_STOP on

BEGIN;

DROP FUNCTION IF EXISTS market_intel.refresh_commodity_mandi_data_quality(text);
DROP TABLE IF EXISTS market_intel.commodity_mandi_data_quality;
DROP VIEW IF EXISTS market_intel.v_gap_day_class;
DROP TABLE IF EXISTS market_intel.known_upstream_gaps;

-- Back to the 017 trigger: commodity and state only, arrivals 0 -> NULL.
CREATE OR REPLACE FUNCTION market_intel.fpi_normalize_prices()
RETURNS trigger
LANGUAGE plpgsql
AS $function$
DECLARE
    v_raw_commodity text := NEW.commodity_name;
    v_raw_state     text := NEW.state_name;
BEGIN
    NEW.state_name     := public.fpi_canonical_state(NEW.state_name);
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

CREATE OR REPLACE VIEW market_intel.v_feed_coverage AS
WITH attempts AS (
    SELECT gs::date AS day,
           'live_run:' || l.run_id::text AS source,
           coalesce(l.status, 'error') = 'ok' AS succeeded
      FROM market_intel.daily_import_log l,
           generate_series(l.date_from::timestamp, l.date_to::timestamp,
                           interval '1 day') gs
     WHERE l.date_from IS NOT NULL AND l.date_to IS NOT NULL
    UNION ALL
    SELECT gs::date,
           'feed_run:' || coalesce(s.phase, '') || ':' || coalesce(s.unit, ''),
           coalesce(s.status, 'error') <> 'error'
      FROM market_intel.daily_import_state s,
           generate_series(s.range_start::timestamp, s.range_end::timestamp,
                           interval '1 day') gs
     WHERE s.range_start IS NOT NULL AND s.range_end IS NOT NULL
    UNION ALL
    SELECT gs::date, 'backfill_hf:' || b.year, true
      FROM public.backfill_hf_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           make_date(b.year, 12, 31)::timestamp, interval '1 day') gs
    UNION ALL
    SELECT gs::date, 'backfill_mi:' || b.year, true
      FROM public.backfill_mi_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           make_date(b.year, 12, 31)::timestamp, interval '1 day') gs
)
SELECT day,
       bool_or(succeeded) AS covered,
       min(source) FILTER (WHERE succeeded) AS coverage_source
  FROM attempts
 GROUP BY day;

COMMIT;
