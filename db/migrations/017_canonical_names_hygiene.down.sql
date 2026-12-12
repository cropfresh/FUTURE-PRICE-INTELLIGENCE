-- 017 — down: restore the pre-rewrite spellings and drop the Phase 2 objects.
--
-- The 854k state and 4k commodity rewrites are restored exactly from
-- market_intel.name_rewrite_log (run_id '017'), which holds a pre-image of
-- every rewritten row. Tables are dropped after the restore.
--
\set ON_ERROR_STOP on

BEGIN;

-- 1. Restore rewritten spellings from the pre-image log.
UPDATE market_intel.mandi_prices p
   SET commodity_name = l.old_value
  FROM market_intel.name_rewrite_log l
 WHERE l.run_id = '017'
   AND l.column_name = 'commodity_name'
   AND p.id = l.row_id
   AND p.commodity_name = l.new_value;

UPDATE market_intel.mandi_prices p
   SET state_name = l.old_value
  FROM market_intel.name_rewrite_log l
 WHERE l.run_id = '017'
   AND l.column_name = 'state_name'
   AND p.id = l.row_id
   AND p.state_name = l.new_value;

-- 2. Drop the write-time enforcement.
DROP TRIGGER IF EXISTS trg_fpi_normalize_prices ON market_intel.mandi_prices;
DROP FUNCTION IF EXISTS market_intel.fpi_normalize_prices();
ALTER TABLE market_intel.mandi_prices
    DROP CONSTRAINT IF EXISTS ck_mandi_prices_arrivals_positive;

-- 3. Drop the lookup functions and the alias layer.
DROP FUNCTION IF EXISTS public.fpi_canonical_location(text, text, text);
DROP FUNCTION IF EXISTS public.fpi_canonical_commodity(text);
DROP FUNCTION IF EXISTS public.fpi_canonical_state(text);

DROP TABLE IF EXISTS public.mandi_geo_link;
DROP TABLE IF EXISTS public.location_alias;
DROP TABLE IF EXISTS public.state_alias;

ALTER TABLE public.commodity_alias DROP COLUMN IF EXISTS norm_key;
ALTER TABLE public.commodity_alias DROP COLUMN IF EXISTS updated_at;

-- 4. Drop the hygiene and gap ledgers.
DROP VIEW IF EXISTS market_intel.v_mandi_prices_clean;
DROP VIEW IF EXISTS market_intel.v_feed_coverage;
DROP TABLE IF EXISTS market_intel.calendar_gaps;
DROP TABLE IF EXISTS market_intel.arrival_availability;
DROP TABLE IF EXISTS market_intel.price_quarantine;
DROP TABLE IF EXISTS market_intel.hygiene_runs;
DROP TABLE IF EXISTS market_intel.name_quarantine;
DROP TABLE IF EXISTS market_intel.name_rewrite_log;

COMMIT;
