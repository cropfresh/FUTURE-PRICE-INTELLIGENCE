-- 028_data_quality_alias_and_gap_repair.up.sql — two disproved claims, repaired
-- with the evidence that disproved them.
--
-- 1. Five commodity spellings are stored in market_intel.mandi_prices with no
--    row in public.commodity_alias: Chandrashoor, Coleus, macoy, pippali (11 rows
--    between them) and Jamamkhan (1 row, 2026-08-12). They are real feed
--    spellings, not debris, but the identity layer never learned them, so
--    `test_every_commodity_spelling_is_aliased` and
--    `test_no_unmapped_commodity_spelling` fail and any roll-up keyed on
--    commodity_alias silently drops those rows. Each becomes its own uncurated
--    commodity_master entry — the established pattern for a spelling with no
--    curated counterpart (cf. 'vadang', 'Pepper garbled') — and an 'exact' alias,
--    so the spelling resolves to an identity instead of being guessed at.
--    While the 2026 archive backfill runs, new spellings can still appear; this
--    file is idempotent, so the alias sweep can be repeated as they do.
--
-- 2. gap_id 10 claimed 2025-11-07..2025-11-28 was upstream loss ("requested and
--    came back empty"). Disproved on 2026-12-14: a probe of the history resource
--    (35985678-0d79-46b4-9ed6-6f13308a1d24) for Arrival_Date 17/11/2025 returned
--    total = 17,112. The days are recoverable backlog, so the row is removed from
--    the curated ledger. The remaining evidence for those days is
--    v_feed_coverage's backfill_hf:2025 attempt record, so v_gap_day_class keeps
--    classifying them as upstream_gap — a separate, still-open over-claim of that
--    view (it covers a whole year, not the days that returned rows).
--
-- Every statement is idempotent: re-running this file changes nothing.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
--            -f db/migrations/028_data_quality_alias_and_gap_repair.up.sql
\set ON_ERROR_STOP on

BEGIN;

-- 1. Commodity identities for the four unaliased spellings.
--    Two statements on purpose: a data-modifying CTE's rows are invisible to the
--    rest of its own statement, so the alias insert has to come after the commit
--    of the master insert (both inside this transaction).
INSERT INTO public.commodity_master (commodity_name, commodity_norm, curated)
SELECT v.name, public.fpi_norm(v.name), false
  FROM (VALUES ('Chandrashoor'), ('Coleus'), ('macoy'), ('pippali'),
               ('Jamamkhan')) AS v(name)
 WHERE NOT EXISTS (SELECT 1 FROM public.commodity_master m
                    WHERE m.commodity_norm = public.fpi_norm(v.name));

INSERT INTO public.commodity_alias (raw_name, commodity_id, match_rule, norm_key)
SELECT v.name, m.commodity_id, 'exact', public.fpi_norm(v.name)
  FROM (VALUES ('Chandrashoor'), ('Coleus'), ('macoy'), ('pippali'),
               ('Jamamkhan')) AS v(name)
  JOIN public.commodity_master m ON m.commodity_norm = public.fpi_norm(v.name)
 WHERE NOT EXISTS (SELECT 1 FROM public.commodity_alias a WHERE a.raw_name = v.name);

-- 2. The disproved upstream-gap claim.
DELETE FROM market_intel.known_upstream_gaps
 WHERE source = 'data.gov.in'
   AND gap_start = DATE '2025-11-07'
   AND gap_end = DATE '2025-11-28';

COMMIT;
