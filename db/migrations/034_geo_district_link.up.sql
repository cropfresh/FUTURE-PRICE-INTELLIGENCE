-- 034_geo_district_link.up.sql — REQ-13: geo_entity carries its district.
--
-- What: fills market_intel.geo_entity.district_name per market_id from the
--       district evidence that exists today:
--         1. the district consensus of the market's canonical store rows
--            (market_intel.mandi_prices linked to market_id via
--            market_alias): the district with the most rows, ties broken by
--            district name;
--         2. where no canonical row carries a district, public.mandi_geo's
--            district matched by the same normalized-name rule 024 used for
--            coordinates (lowest lat/lon, then district).
-- Why:  024's INSERT wrote a literal NULL for district_name even though the
--       evidence exists (REQ-13: link each mandi to its district and state).
--       Data-backed values only: a market with no district evidence anywhere
--       stays NULL (missing stays NULL, never guessed). No row is dropped or
--       re-keyed; market_id is untouched.
-- Idempotent: only rows whose district_name IS NULL are filled, so a second
-- run changes nothing.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/034_geo_district_link.up.sql
\set ON_ERROR_STOP on

BEGIN;

-- 1. District consensus of each market's canonical store rows.
WITH votes AS (
    SELECT ma.market_id,
           btrim(mp.district_name) AS district_name,
           count(*) AS n
      FROM market_intel.mandi_prices mp
      JOIN market_intel.market_alias ma
        ON ma.state_name = mp.state_name
       AND ma.raw_name   = mp.market_name
     WHERE mp.district_name IS NOT NULL
       AND btrim(mp.district_name) <> ''
     GROUP BY ma.market_id, btrim(mp.district_name)
),
consensus AS (
    SELECT DISTINCT ON (market_id)
           market_id,
           district_name
      FROM votes
     ORDER BY market_id, n DESC, district_name
)
UPDATE market_intel.geo_entity g
   SET district_name = c.district_name,
       updated_at    = now()
  FROM consensus c
 WHERE c.market_id = g.market_id
   AND g.district_name IS NULL;

-- 2. Fallback: public.mandi_geo.district matched by the same normalized-name
--    rule 024 used for coordinates.
WITH rest AS (
    SELECT g.market_id,
           upper(regexp_replace(g.market_name, '[^A-Za-z]', '', 'g')) AS norm
      FROM market_intel.geo_entity g
     WHERE g.district_name IS NULL
),
geo AS (
    SELECT upper(regexp_replace(mg.mandi, '[^A-Za-z]', '', 'g')) AS norm,
           btrim(mg.district) AS district,
           mg.lat,
           mg.lon
      FROM public.mandi_geo mg
     WHERE mg.district IS NOT NULL
       AND btrim(mg.district) <> ''
),
pick AS (
    SELECT DISTINCT ON (r.market_id)
           r.market_id,
           geo.district
      FROM rest r
      JOIN geo ON geo.norm = r.norm
     ORDER BY r.market_id, geo.lat NULLS LAST, geo.lon NULLS LAST, geo.district
)
UPDATE market_intel.geo_entity g
   SET district_name = p.district,
       updated_at    = now()
  FROM pick p
 WHERE p.market_id = g.market_id
   AND g.district_name IS NULL;

COMMIT;
