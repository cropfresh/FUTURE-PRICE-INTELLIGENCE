-- 014 — consolidate public.mandi_prices into market_intel.mandi_prices.
--
-- Only rows that are valid AND have no counterpart in market_intel under the
-- business key are copied:
--     (state, district, market, commodity, variety, grade, arrival_date)
-- public.mandi_prices' own unique key is (commodity, mandi, arrival_date,
-- variety, grade) — it has no state/district — so it cannot be trusted for
-- cross-store dedupe; the anti-join against market_intel decides.
--
-- Rows are tagged source_file = 'backfill_public.<date>' so the rollback can
-- delete exactly what this migration inserted and nothing else.
--
-- Batched one INSERT per arrival_date (via \gexec). Each statement commits on
-- its own (this file is not wrapped in a transaction), so a failure leaves the
-- completed days committed and a rerun skips them — the anti-join is
-- idempotent. Existing market_intel rows are never updated or overwritten.
--
-- Apply:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/014_consolidate_public_prices.up.sql
-- Rollback: db/migrations/014_consolidate_public_prices.down.sql
--
-- Prerequisite: market_intel.mandi_prices must already exist. A database built
-- from db/init alone only has the public.* layout — add
-- scripts/sql/001_create_market_intel_schema.sql before this file.

\set ON_ERROR_STOP on
\set backfill_tag 'backfill_public.2026-12-10'

SET synchronous_commit = off;

SELECT format($sql$
INSERT INTO market_intel.mandi_prices
    (state_name, district_name, market_name, commodity_name, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file)
SELECT p.state, p.district, p.mandi, p.commodity, p.variety, p.grade,
       p.arrival_date, p.min_price, p.max_price, p.modal_price, %L
FROM public.mandi_prices p
WHERE p.arrival_date = %L
  AND p.modal_price > 0
  AND p.arrival_date IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM market_intel.mandi_prices m
      WHERE m.state_name     = p.state
        AND m.district_name  = p.district
        AND m.market_name    = p.mandi
        AND m.commodity_name = p.commodity
        AND m.variety IS NOT DISTINCT FROM p.variety
        AND m.grade   IS NOT DISTINCT FROM p.grade
        AND m.arrival_date   = p.arrival_date
  )
ON CONFLICT DO NOTHING
$sql$, :'backfill_tag', d.arrival_date)
FROM (SELECT DISTINCT arrival_date FROM public.mandi_prices ORDER BY 1) d
\gexec

ANALYZE market_intel.mandi_prices;
