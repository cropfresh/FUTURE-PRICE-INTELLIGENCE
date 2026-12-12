-- 014 rollback — remove exactly the rows 014_consolidate_public_prices.up.sql
-- inserted, identified by their source_file tag. Rows that were already in
-- market_intel.mandi_prices keep their original source_file and are untouched.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/014_consolidate_public_prices.down.sql

\set ON_ERROR_STOP on
\set backfill_tag 'backfill_public.2026-12-10'

DELETE FROM market_intel.mandi_prices
WHERE source_file = :'backfill_tag';

ANALYZE market_intel.mandi_prices;
