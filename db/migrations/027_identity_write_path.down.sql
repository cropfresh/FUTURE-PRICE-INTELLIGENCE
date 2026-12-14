-- 027_identity_write_path.down.sql — remove the write-path ledger and view.
--
-- The ledger is evidence, not state the store depends on: dropping it loses the
-- record of which landing rows were refused, but no row in
-- market_intel.mandi_prices changes. Take a copy first if the log matters:
--   \copy (SELECT * FROM market_intel.ingest_dupe_log) TO 'ingest_dupe_log.csv' CSV HEADER
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
--            -f db/migrations/027_identity_write_path.down.sql
\set ON_ERROR_STOP on

BEGIN;

DROP VIEW IF EXISTS market_intel.v_mandi_prices_provenance;
DROP TABLE IF EXISTS market_intel.ingest_dupe_log;

COMMIT;
