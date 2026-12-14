-- 020_market_identity.down.sql — undo 020_market_identity.up.sql.
--
-- Drops the three identity tables and their views. mandi_prices is not touched:
-- 020 only reads it. The merge evidence and the alias ids go with the tables —
-- export them first if the merge decisions are to be kept.
--
-- Run 022_price_identity_view.down.sql first: v_mandi_prices_clean selects from
-- market_alias, and DROP TABLE would fail while that view exists.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/020_market_identity.down.sql
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS market_intel.v_place_rename_candidates;
DROP VIEW IF EXISTS market_intel.v_market_merge_review;

DROP TABLE IF EXISTS market_intel.market_alias;
DROP TABLE IF EXISTS market_intel.market_merge_evidence;
DROP TABLE IF EXISTS market_intel.market_master;

COMMIT;
