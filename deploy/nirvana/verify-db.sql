-- CropFresh FPI — read-only deployment checks for market_intel.
-- psql -v ON_ERROR_STOP=1 -d market_intel -f deploy/nirvana/verify-db.sql
-- Every check raises an exception, so a non-zero exit means "do not serve traffic".
\set ON_ERROR_STOP on
\timing off

\echo '--- schemas and tables'
DO $$
DECLARE missing text;
BEGIN
  IF to_regclass('market_intel.mandi_prices') IS NULL THEN
    RAISE EXCEPTION 'market_intel.mandi_prices is missing';
  END IF;
  SELECT string_agg(t, ', ') INTO missing
  FROM unnest(ARRAY['market_intel.commodities','market_intel.price_forecasts']) t
  WHERE to_regclass(t) IS NULL;
  IF missing IS NOT NULL THEN
    RAISE NOTICE 'not present in this snapshot: %', missing;
  END IF;
END $$;

\echo '--- extensions (expect plpgsql only)'
SELECT coalesce(string_agg(extname, ', ' ORDER BY extname), 'none') AS extensions,
       count(*) FILTER (WHERE extname LIKE 'timescale%') AS timescale_extensions
FROM pg_extension;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_extension WHERE extname LIKE 'timescale%') THEN
    RAISE EXCEPTION 'TimescaleDB is installed; this deployment must be plain plpgsql';
  END IF;
END $$;

\echo '--- row count and dates'
SELECT count(*)                                        AS rows,
       min(arrival_date)                               AS first_arrival,
       max(arrival_date)                               AS last_arrival,
       count(*) FILTER (WHERE arrivals_tonnes IS NULL) AS arrivals_null,
       count(*) FILTER (WHERE arrivals_tonnes IS NOT NULL) AS arrivals_set
FROM market_intel.mandi_prices;

DO $$
BEGIN
  IF (SELECT count(*) FROM market_intel.mandi_prices) = 0 THEN
    RAISE EXCEPTION 'market_intel.mandi_prices is empty; the restore did not load data';
  END IF;
END $$;

\echo '--- test debris (expect 0)'
SELECT count(*) AS zztest_rows
FROM market_intel.mandi_prices
WHERE state_name LIKE 'ZZTest%' OR district_name LIKE 'ZZTest%' OR market_name LIKE 'ZZTest%';

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM market_intel.mandi_prices
             WHERE state_name LIKE 'ZZTest%' OR district_name LIKE 'ZZTest%' OR market_name LIKE 'ZZTest%') THEN
    RAISE EXCEPTION 'ZZTest debris found in market_intel.mandi_prices';
  END IF;
END $$;

\echo '--- duplicate groups on the business key (expect 0)'
SELECT count(*) AS duplicate_groups FROM (
  SELECT 1 FROM market_intel.mandi_prices
  GROUP BY state_name, district_name, market_name, arrival_date,
           commodity_name, variety, grade
  HAVING count(*) > 1
) d;

DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM market_intel.mandi_prices
    GROUP BY state_name, district_name, market_name, arrival_date,
             commodity_name, variety, grade
    HAVING count(*) > 1
  ) THEN
    RAISE EXCEPTION 'duplicate business keys present; run restore-fpi.sh dedupe step';
  END IF;
END $$;

\echo '--- business-key index'
SELECT indexrelid::regclass AS index_name, pg_get_indexdef(indexrelid) AS indexdef
FROM pg_index
WHERE indrelid = 'market_intel.mandi_prices'::regclass
  AND indisunique
  AND indexprs IS NULL;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_index WHERE indrelid = 'market_intel.mandi_prices'::regclass AND indisunique) THEN
    RAISE EXCEPTION 'no unique index on market_intel.mandi_prices';
  END IF;
END $$;

\echo '--- null arrival metric is preserved, never backfilled'
SELECT attnotnull AS arrivals_not_null,
       col_description('market_intel.mandi_prices'::regclass, attnum) AS comment
FROM pg_attribute
WHERE attrelid = 'market_intel.mandi_prices'::regclass AND attname = 'arrivals_tonnes';

\echo '--- database size'
SELECT pg_size_pretty(pg_database_size(current_database())) AS database_size;
