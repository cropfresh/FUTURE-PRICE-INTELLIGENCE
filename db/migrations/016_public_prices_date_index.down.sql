-- 016 rollback — drop the index 016_public_prices_date_index.up.sql created.
-- uq_mandi_prices and ix_mandi_prices_state_date predate 016 and stay.
--
-- Do NOT run inside a transaction: DROP INDEX CONCURRENTLY cannot.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/016_public_prices_date_index.down.sql

\set ON_ERROR_STOP on

DROP INDEX CONCURRENTLY IF EXISTS public.idx_mandi_prices_date_commodity_mandi;
