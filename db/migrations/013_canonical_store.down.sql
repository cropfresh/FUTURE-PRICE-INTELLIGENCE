-- 013 rollback — remove the canonical store objects 013_canonical_store.up.sql
-- created. Reverses the deltas first, then the 011/010/009 objects in reverse
-- dependency order.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/013_canonical_store.down.sql
--
-- WARNING: this drops the Phase 1/2/3 derived schema. Raw price history in
-- market_intel.mandi_prices and public.mandi_prices is not touched. Take a
-- pg_dump of the market_intel database first if any of these tables hold data
-- you need (masters and features are rebuildable from raw data + code).

\set ON_ERROR_STOP on

-- Phase 1 deltas
DROP INDEX IF EXISTS public.idx_mandi_master_state_district;
DROP INDEX IF EXISTS public.idx_commodity_alias_commodity_id;

ALTER TABLE public.commodity_alias
    DROP CONSTRAINT IF EXISTS commodity_alias_match_rule_check;
ALTER TABLE public.commodity_alias
    DROP COLUMN IF EXISTS match_rule;

ALTER TABLE public.commodity_master
    DROP COLUMN IF EXISTS is_active;
ALTER TABLE public.commodity_master
    DROP COLUMN IF EXISTS canonical_name;

-- 010 — feature store
DROP SCHEMA IF EXISTS features CASCADE;

-- 011 — backtest result tables. The backtests schema itself predates 013 (it
-- already holds the v_forecast_* views from 012), so the schema and those views
-- stay; only the three base tables 011 created are dropped.
DROP TABLE IF EXISTS backtests.baseline_predictions CASCADE;
DROP TABLE IF EXISTS backtests.baseline_metrics CASCADE;
DROP TABLE IF EXISTS backtests.backtest_runs CASCADE;

-- 009 — Phase 1 data foundation
DROP TABLE IF EXISTS public.daily_mandi_price_aggregates CASCADE;
DROP TABLE IF EXISTS public.commodity_mandi_data_quality CASCADE;
DROP TABLE IF EXISTS public.mandi_master CASCADE;
DROP TABLE IF EXISTS public.commodity_alias CASCADE;
DROP TABLE IF EXISTS public.commodity_master CASCADE;
DROP TABLE IF EXISTS public.district_master CASCADE;
DROP TABLE IF EXISTS public.state_master CASCADE;
DROP FUNCTION IF EXISTS public.fpi_norm(text);
