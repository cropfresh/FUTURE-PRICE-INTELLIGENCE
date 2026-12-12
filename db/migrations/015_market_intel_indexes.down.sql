-- 015 rollback — drop the index 015_market_intel_indexes.up.sql created.
-- idx_mandi_prices_commodity_date predates 015 and is left in place.
--
-- Do NOT run inside a transaction: DROP INDEX CONCURRENTLY cannot.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/015_market_intel_indexes.down.sql

\set ON_ERROR_STOP on

DROP INDEX CONCURRENTLY IF EXISTS market_intel.idx_mandi_prices_state_commodity_date;
