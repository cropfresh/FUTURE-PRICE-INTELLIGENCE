-- 019_mandi_prices_dedupe.down.sql — undo 019_mandi_prices_dedupe.up.sql.
--
-- Order matters: the unique index has to go before the archived rows can come
-- back, because the restored rows are exactly the ones it forbids.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/019_mandi_prices_dedupe.down.sql
--
-- Note: rolled-back duplicates come back as they were. If a future feed ever
-- writes NULL into a key column, those rows are outside ux_mandi_prices_business_key
-- (btree keeps NULLs distinct); the dedupe CTE above still treats them as equal.
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS market_intel.v_dupe_review;
DROP INDEX IF EXISTS market_intel.ux_mandi_prices_business_key;

INSERT INTO market_intel.mandi_prices
       (id, state_name, district_name, market_name, commodity_name, variety,
        grade, arrival_date, min_price, max_price, modal_price, arrivals_tonnes,
        source_file, loaded_at)
SELECT id, state_name, district_name, market_name, commodity_name, variety,
       grade, arrival_date, min_price, max_price, modal_price, arrivals_tonnes,
       source_file, loaded_at
  FROM market_intel.mandi_prices_dupe_archive
ON CONFLICT (id) DO NOTHING;

DROP TABLE IF EXISTS market_intel.mandi_prices_dupe_archive;

COMMIT;
