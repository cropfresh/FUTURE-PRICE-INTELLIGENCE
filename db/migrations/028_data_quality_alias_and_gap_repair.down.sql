-- 028_data_quality_alias_and_gap_repair.down.sql — reverse the 028 repairs.
--
-- Removing the four commodity identities also removes their alias rows (via
-- ON DELETE CASCADE where declared, explicitly otherwise); no row in
-- market_intel.mandi_prices changes either way — the spellings simply stop being
-- mapped. Re-inserting the gap row restores the claim that 2025-11-07..2025-11-28
-- was upstream loss, which the 2026-12-14 probe disproved; only do that if the
-- probe is shown wrong.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
--            -f db/migrations/028_data_quality_alias_and_gap_repair.down.sql
\set ON_ERROR_STOP on

BEGIN;

DELETE FROM public.commodity_alias
 WHERE raw_name IN ('Chandrashoor', 'Coleus', 'macoy', 'pippali');

DELETE FROM public.commodity_master
 WHERE commodity_norm IN (public.fpi_norm('Chandrashoor'), public.fpi_norm('Coleus'),
                          public.fpi_norm('macoy'), public.fpi_norm('pippali'))
   AND NOT EXISTS (SELECT 1 FROM public.commodity_alias a
                    WHERE a.commodity_id = commodity_master.commodity_id);

INSERT INTO market_intel.known_upstream_gaps
       (gap_start, gap_end, source, reason, evidence)
SELECT DATE '2025-11-07', DATE '2025-11-28', 'data.gov.in', 'source archive gap',
       '22 consecutive calendar days with zero rows while neighbouring days carry '
       '5,000-8,000 rows; the 2025 archive backfill (public.backfill_mi_state year '
       '2025) covers the whole year, so the days were requested and came back empty.'
 WHERE NOT EXISTS (SELECT 1 FROM market_intel.known_upstream_gaps g
                    WHERE g.source = 'data.gov.in'
                      AND g.gap_start = DATE '2025-11-07'
                      AND g.gap_end = DATE '2025-11-28');

COMMIT;
