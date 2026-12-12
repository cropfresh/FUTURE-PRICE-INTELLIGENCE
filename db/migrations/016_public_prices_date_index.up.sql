-- 016 — date-led index on public.mandi_prices (the serving store).
--
-- public.mandi_prices had no index whose leading column is arrival_date:
-- uq_mandi_prices leads with commodity and ix_mandi_prices_state_date leads
-- with state. Any query that filters a date window without binding a
-- commodity or state therefore full-scans ~8.6M index entries plus one heap
-- fetch each. The crop-view coverage query (tests/test_crop_view.py:_a_commodity
-- and the same gate in the view) is the concrete case: it ran for minutes.
--
-- (arrival_date, commodity, mandi) INCLUDE (modal_price) lets that query run
-- as an index-only scan over the window, and also serves bare
-- max(arrival_date) / data-currency lookups via a backward index scan.
--
-- CONCURRENTLY: an 8.6M-row build must not hold a SHARE lock on the table
-- the daily ingest writes to. Do NOT run inside a transaction block; a failed
-- concurrent build leaves an INVALID index behind — drop it and rerun.
--
-- Apply:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/016_public_prices_date_index.up.sql
-- Rollback: db/migrations/016_public_prices_date_index.down.sql

\set ON_ERROR_STOP on

CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_mandi_prices_date_commodity_mandi
    ON public.mandi_prices (arrival_date, commodity, mandi) INCLUDE (modal_price);

ANALYZE public.mandi_prices;
