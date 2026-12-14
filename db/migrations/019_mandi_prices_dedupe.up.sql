-- 019_mandi_prices_dedupe.up.sql — R2: one row per business key.
--
-- Business key: (state_name, district_name, market_name, arrival_date,
--                commodity_name, variety, grade)
--
-- The table already carries uq_mandi_price_record, which adds source_file, so
-- the same fact loaded from two feeds (parquet vs data.gov.in) is stored twice.
-- This migration keeps the earliest-loaded row of every key and moves the rest
-- to market_intel.mandi_prices_dupe_archive, where nothing is lost:
--
--   dedupe_reason = 'identical'     prices and arrivals equal to the kept row
--   dedupe_reason = 'price_differs' prices disagree — archived for review,
--                                   listed by market_intel.v_dupe_review
--
-- Then it builds ux_mandi_prices_business_key (the index the VM already has).
-- The archive is the undo log; 019_mandi_prices_dedupe.down.sql puts every row
-- back.  Idempotent: a second run finds no duplicate keys and inserts nothing.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/019_mandi_prices_dedupe.up.sql
\set ON_ERROR_STOP on

BEGIN;

SET LOCAL work_mem = '512MB';
SET LOCAL max_parallel_workers_per_gather = 4;

CREATE TABLE IF NOT EXISTS market_intel.mandi_prices_dupe_archive
    (LIKE market_intel.mandi_prices);

ALTER TABLE market_intel.mandi_prices_dupe_archive
    ADD COLUMN IF NOT EXISTS archived_at    timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN IF NOT EXISTS dedupe_reason  text,
    ADD COLUMN IF NOT EXISTS kept_id        bigint;

COMMENT ON TABLE market_intel.mandi_prices_dupe_archive IS
    'Rows removed from market_intel.mandi_prices by 019 (same 7-column business '
    'key). dedupe_reason = identical | price_differs. kept_id is the surviving row.';

CREATE UNIQUE INDEX IF NOT EXISTS ux_dupe_archive_id_reason
    ON market_intel.mandi_prices_dupe_archive (id, dedupe_reason);

-- 1. Rank rows inside every duplicated key and classify them against the row
--    that will survive (earliest loaded_at, then lowest id).
WITH dup AS MATERIALIZED (
    SELECT state_name, district_name, market_name, arrival_date,
           commodity_name, variety, grade
      FROM market_intel.mandi_prices
     GROUP BY 1, 2, 3, 4, 5, 6, 7
    HAVING count(*) > 1
),
ranked AS MATERIALIZED (
    SELECT p.id,
           p.min_price, p.max_price, p.modal_price, p.arrivals_tonnes,
           row_number() OVER w                                   AS rn,
           first_value(p.id)              OVER w                 AS kept_id,
           first_value(p.min_price)       OVER w                 AS kept_min,
           first_value(p.max_price)       OVER w                 AS kept_max,
           first_value(p.modal_price)     OVER w                 AS kept_modal,
           first_value(p.arrivals_tonnes) OVER w                 AS kept_arrivals
      FROM market_intel.mandi_prices p
      JOIN dup USING (state_name, district_name, market_name, arrival_date,
                      commodity_name, variety, grade)
    WINDOW w AS (PARTITION BY p.state_name, p.district_name, p.market_name,
                              p.arrival_date, p.commodity_name, p.variety, p.grade
                 ORDER BY p.loaded_at, p.id)
),
extra AS MATERIALIZED (
    SELECT id, kept_id,
           CASE WHEN min_price       IS NOT DISTINCT FROM kept_min
                 AND max_price       IS NOT DISTINCT FROM kept_max
                 AND modal_price     IS NOT DISTINCT FROM kept_modal
                 AND arrivals_tonnes IS NOT DISTINCT FROM kept_arrivals
                THEN 'identical'
                ELSE 'price_differs'
           END AS dedupe_reason
      FROM ranked
     WHERE rn > 1
)
INSERT INTO market_intel.mandi_prices_dupe_archive
       (id, state_name, district_name, market_name, commodity_name, variety,
        grade, arrival_date, min_price, max_price, modal_price, arrivals_tonnes,
        source_file, loaded_at, dedupe_reason, kept_id)
SELECT p.id, p.state_name, p.district_name, p.market_name, p.commodity_name,
       p.variety, p.grade, p.arrival_date, p.min_price, p.max_price,
       p.modal_price, p.arrivals_tonnes, p.source_file, p.loaded_at,
       e.dedupe_reason, e.kept_id
  FROM extra e
  JOIN market_intel.mandi_prices p ON p.id = e.id
ON CONFLICT (id, dedupe_reason) DO NOTHING;

-- 2. Drop the archived rows from the live table (both classes: every value is
--    in the archive, and the down script restores them verbatim).
DELETE FROM market_intel.mandi_prices p
 USING market_intel.mandi_prices_dupe_archive a
 WHERE a.id = p.id;

-- 3. The unique index. Every key column is NOT NULL in the current data, so a
--    plain 7-column btree index enforces the key exactly; if a future feed
--    writes NULLs, those rows fall outside the index (btree treats NULLs as
--    distinct) — see the note in db/migrations/019_*.down.sql.
CREATE UNIQUE INDEX IF NOT EXISTS ux_mandi_prices_business_key
    ON market_intel.mandi_prices
       (state_name, district_name, market_name, arrival_date,
        commodity_name, variety, grade);

-- 4. Review surface: the price-differing rows, next to the row that survived.
CREATE OR REPLACE VIEW market_intel.v_dupe_review AS
SELECT a.dedupe_reason,
       a.state_name, a.district_name, a.market_name,
       a.commodity_name, a.variety, a.grade, a.arrival_date,
       a.id              AS archived_id,
       a.source_file     AS archived_source,
       a.min_price       AS archived_min,
       a.max_price       AS archived_max,
       a.modal_price     AS archived_modal,
       a.loaded_at       AS archived_loaded_at,
       a.kept_id,
       k.source_file     AS kept_source,
       k.min_price       AS kept_min,
       k.max_price       AS kept_max,
       k.modal_price     AS kept_modal,
       k.loaded_at       AS kept_loaded_at
  FROM market_intel.mandi_prices_dupe_archive a
  LEFT JOIN market_intel.mandi_prices k ON k.id = a.kept_id;

COMMENT ON VIEW market_intel.v_dupe_review IS
    'R2 review list: duplicate rows whose prices differed, shown beside the '
    'surviving row. Nothing here is deleted; the archive holds every column.';

COMMIT;
