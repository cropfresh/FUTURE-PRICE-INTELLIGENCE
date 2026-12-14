-- 027_identity_write_path.up.sql — the ingestion write path keeps the identity
-- contract instead of bypassing it.
--
-- 019 collapsed the store to one row per 7-column business key and left
-- market_intel.mandi_prices_dupe_archive as the undo log for what it removed.
-- After that, app/ingestion/datagov.py writes the feed's rows into the canonical
-- table and two things go unrecorded:
--
--   * a spelling no identity map knows is filed under its raw name.
--     market_intel.fpi_normalize_prices() resolves market_name through
--     public.location_alias and falls back to the raw spelling, so an unknown
--     spelling becomes a market of its own — the fragmentation 019 removed, one
--     row at a time. Measured over the 30 days to 2026-12-14: 375 of 3,084
--     spellings (2,899 of 113,964 landing rows, 2.5%) are in neither identity map.
--   * a landing row whose key the store already holds is dropped by
--     ON CONFLICT DO NOTHING with no record of its price or its source file.
--
-- This migration adds the ledger that makes the second case auditable, and the
-- view that answers "which source files backed this kept row?".
--
-- market_intel.ingest_dupe_log records every landing row refused at write time
-- because its business key was already held by another row:
--
--   reason = 'identical'     prices equal the kept row's
--   reason = 'price_differs' prices disagree — kept for review
--
-- It is deliberately NOT an extension of mandi_prices_dupe_archive: that table
-- is LIKE mandi_prices and keyed by (id, dedupe_reason), and a landing row has
-- no canonical id of its own to satisfy it. kept_id points at the surviving
-- market_intel.mandi_prices row.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
--            -f db/migrations/027_identity_write_path.up.sql
\set ON_ERROR_STOP on

BEGIN;

CREATE TABLE IF NOT EXISTS market_intel.ingest_dupe_log (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    state_name     text NOT NULL,
    district_name  text NOT NULL,
    market_name    text NOT NULL,
    commodity_name text NOT NULL,
    variety        text,
    grade          text,
    arrival_date   date NOT NULL,
    min_price      numeric(12,2),
    max_price      numeric(12,2),
    modal_price    numeric(12,2),
    source_file    text,
    kept_id        bigint,
    reason         text NOT NULL,
    decided_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_ingest_dupe_log_reason
        CHECK (reason IN ('identical', 'price_differs'))
);

COMMENT ON TABLE market_intel.ingest_dupe_log IS
    'Landing rows refused by the ingestion write path because their business '
    'key was already held in market_intel.mandi_prices. reason = identical | '
    'price_differs; kept_id is the row that survived. Nothing is lost: every '
    'price column of the refused row is stored here.';

CREATE INDEX IF NOT EXISTS ix_ingest_dupe_log_kept
    ON market_intel.ingest_dupe_log (kept_id);

CREATE INDEX IF NOT EXISTS ix_ingest_dupe_log_key
    ON market_intel.ingest_dupe_log
       (state_name, district_name, market_name, arrival_date, commodity_name);

-- Provenance: the sources behind one kept row, from both ledgers. 019's archive
-- holds the rows removed in the collapse, 027's log holds the rows refused
-- afterwards; a kept row's real source list is its own file plus every file
-- that offered the same key.
CREATE OR REPLACE VIEW market_intel.v_mandi_prices_provenance AS
SELECT p.id            AS kept_id,
       p.state_name, p.district_name, p.market_name,
       p.commodity_name, p.variety, p.grade, p.arrival_date,
       p.source_file   AS kept_source,
       ARRAY(
           SELECT DISTINCT f
             FROM unnest(
                 ARRAY[p.source_file]
                 || COALESCE((SELECT array_agg(a.source_file)
                                FROM market_intel.mandi_prices_dupe_archive a
                               WHERE a.kept_id = p.id), '{}')
                 || COALESCE((SELECT array_agg(l.source_file)
                                FROM market_intel.ingest_dupe_log l
                               WHERE l.kept_id = p.id), '{}')
             ) AS f
            WHERE f IS NOT NULL
            ORDER BY f
       )               AS source_files,
       (SELECT count(*)
          FROM market_intel.mandi_prices_dupe_archive a
         WHERE a.kept_id = p.id)                       AS archived_duplicates,
       (SELECT count(*)
          FROM market_intel.ingest_dupe_log l
         WHERE l.kept_id = p.id)                       AS logged_duplicates
  FROM market_intel.mandi_prices p;

COMMENT ON VIEW market_intel.v_mandi_prices_provenance IS
    'Per kept row: every source file that offered its business key, from the '
    'row itself, the 019 collapse archive and the 027 write-path log.';

COMMIT;
