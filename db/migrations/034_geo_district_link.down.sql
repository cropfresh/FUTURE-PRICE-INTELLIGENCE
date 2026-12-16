-- 034_geo_district_link.down.sql — restore the pre-034 state: district_name NULL.
--
-- 024 wrote district_name as a literal NULL on every geo_entity row, and 034
-- fills it from district evidence. Reverting sets every row back to NULL —
-- the exact state 034 found.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/034_geo_district_link.down.sql
\set ON_ERROR_STOP on

BEGIN;

UPDATE market_intel.geo_entity
   SET district_name = NULL,
       updated_at    = now();

COMMIT;
