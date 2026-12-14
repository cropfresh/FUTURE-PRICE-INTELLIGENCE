-- 021_commodity_identity.down.sql — undo 021_commodity_identity.up.sql.
--
-- Removes the category table, the four alias rows and the three master rows.
-- The master rows are deleted by the ids 021 itself recorded in
-- market_intel.commodity_master_added, not by name, so a same-named row that
-- existed before the migration can never be removed here.
-- The four alias rows did not exist before 021; if one of them had existed with
-- another match_rule, the up migration overwrote it (match_rule='manual') and
-- this script cannot put the old target back — re-map by hand if that applies.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/021_commodity_identity.down.sql
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS market_intel.v_commodity_identity_review;
DROP VIEW IF EXISTS market_intel.v_commodity_id_collisions;
DROP TABLE IF EXISTS market_intel.commodity_category;

DELETE FROM public.commodity_alias
 WHERE match_rule = 'manual'
   AND raw_name IN ('Avocado', 'Khandsari (Desi Khand)', 'Rayee', 'Strawberry');

-- The ledger holds a foreign key to commodity_master, so its rows have to go
-- before the master rows they point at; the ids are carried in a temp table.
DROP TABLE IF EXISTS k2_021_master_ids;
CREATE TEMP TABLE k2_021_master_ids ON COMMIT DROP AS
SELECT commodity_id FROM market_intel.commodity_master_added;

DELETE FROM market_intel.commodity_master_added;

DELETE FROM public.commodity_master m
 USING k2_021_master_ids t
 WHERE m.commodity_id = t.commodity_id;

DROP TABLE IF EXISTS market_intel.commodity_master_added;

COMMIT;
