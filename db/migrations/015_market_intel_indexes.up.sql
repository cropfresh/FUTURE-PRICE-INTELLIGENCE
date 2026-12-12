-- 015 — query indexes on market_intel.mandi_prices.
--
-- The commodity-level index (commodity_name, arrival_date) already exists as
-- idx_mandi_prices_commodity_date, so only the state-level one is created here.
-- Both builds are CONCURRENTLY: 28M rows / ~11 GB, and a plain CREATE INDEX
-- would hold a SHARE lock that blocks the ingest for the whole build.
--
-- Do NOT run this file inside a transaction (no psql -1, no BEGIN): CREATE
-- INDEX CONCURRENTLY cannot run in a transaction block. A failed concurrent
-- build leaves an INVALID index behind — drop it and rerun.
--
-- Apply:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/015_market_intel_indexes.up.sql
-- Rollback: db/migrations/015_market_intel_indexes.down.sql

\set ON_ERROR_STOP on

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_mandi_prices_state_commodity_date
    ON market_intel.mandi_prices (state_name, commodity_name, arrival_date);

ANALYZE market_intel.mandi_prices;
