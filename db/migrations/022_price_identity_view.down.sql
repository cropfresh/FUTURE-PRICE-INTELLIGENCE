-- 022_price_identity_view.down.sql — restore the 14-column view, drop the rest.
--
-- CREATE OR REPLACE cannot remove columns, so the old view is dropped and
-- recreated with its original definition (copied from pg_get_viewdef on
-- 2026-12-14, before 022).
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/022_price_identity_view.down.sql
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS market_intel.v_price_identity_quarantine;
DROP VIEW IF EXISTS market_intel.v_mandi_prices_price_clean;
DROP VIEW IF EXISTS market_intel.v_mandi_prices_clean;

CREATE VIEW market_intel.v_mandi_prices_clean AS
 SELECT id, state_name, district_name, market_name, commodity_name, variety, grade,
        arrival_date, min_price, max_price, modal_price, arrivals_tonnes,
        source_file, loaded_at
   FROM market_intel.mandi_prices p
  WHERE modal_price > 0::numeric
    AND (min_price IS NULL OR max_price IS NULL OR min_price <= max_price)
    AND NOT (EXISTS ( SELECT 1
                        FROM market_intel.price_quarantine q
                       WHERE q.row_id = p.id AND q.reason = 'price_spike'::text));

DROP TABLE IF EXISTS market_intel.grade_group_map;

COMMIT;
