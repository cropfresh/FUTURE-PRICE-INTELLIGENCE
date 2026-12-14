-- 021_commodity_identity.up.sql — R7: close the commodity gaps, add category.
--
-- Facts this migration acts on (K1/R7):
--   * mandi_prices holds 399 commodity spellings; public.commodity_master has
--     395 of them, so 4 spellings had no alias row and fell out of every
--     commodity-level join: Avocado, Khandsari (Desi Khand), Rayee, Strawberry
--     (1, 1, 2 and 1 rows in the table respectively).
--   * public.commodity_master.commodity_group is empty in all 395 rows.
--   * Agmarknet's own filter API groups commodities into 16 shop groups; the
--     reviewed map is db/migrations/021_commodity_category.csv (399 rows, taken
--     from that API's list; see lab/k1/07_price_qc.sql for how it was derived).
--
-- Actions, all additive:
--   1. three master rows for the commodities the master lacks (ids assigned by
--      the identity column and recorded in market_intel.commodity_master_added,
--      so the down script deletes exactly these rows);
--   2. four alias rows — Rayee folds into the existing Mustard (id 219), which
--      is what the word means, even though Agmarknet files Rayee under Spices;
--   3. market_intel.commodity_category: one category per commodity_id, taken
--      from the CSV row with the most price rows when several spellings differ.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/021_commodity_identity.up.sql
--        (run from the repository root — the CSV path below is relative to it)
\set ON_ERROR_STOP on

BEGIN;

SET LOCAL work_mem = '128MB';

CREATE TABLE IF NOT EXISTS market_intel.commodity_category (
    commodity_id    integer     PRIMARY KEY REFERENCES public.commodity_master (commodity_id),
    category        text        NOT NULL,   -- vegetable|fruit|cereal|pulse|oilseed|spice|flower|other
    agmarknet_group text,                   -- Agmarknet's own group name, kept for audit
    source_rows     bigint,                 -- price rows behind the chosen spelling
    updated_at      timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE market_intel.commodity_category IS
    'R7 category per commodity_id, from the Agmarknet commodity-group list '
    '(db/migrations/021_commodity_category.csv).';

-- 1. the three commodities with no master row at all.
--    commodity_id is GENERATED ALWAYS AS IDENTITY, so the id is left to the
--    database; the ledger table below records which rows this migration added
--    so the down script can remove exactly those and nothing else.
CREATE TABLE IF NOT EXISTS market_intel.commodity_master_added (
    commodity_id integer     PRIMARY KEY REFERENCES public.commodity_master (commodity_id),
    applied_at   timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE market_intel.commodity_master_added IS
    'Master rows created by migration 021 (R7), so its down script deletes by '
    'identity instead of by name.';

WITH ins AS (
    INSERT INTO public.commodity_master
           (commodity_name, commodity_norm, unit,
            commodity_group, curated, is_active, created_at, updated_at)
    SELECT v.commodity_name, public.fpi_norm(v.commodity_name),
           'Rs per Quint', v.commodity_group, false, true, now(), now()
      FROM (VALUES
              ('Avocado',                'Fruits'),
              ('Khandsari (Desi Khand)', 'Others'),
              ('Strawberry',             'Fruits')
           ) AS v (commodity_name, commodity_group)
     WHERE NOT EXISTS (SELECT 1 FROM public.commodity_master m
                        WHERE m.commodity_norm = public.fpi_norm(v.commodity_name))
    ON CONFLICT DO NOTHING
    RETURNING commodity_id
)
INSERT INTO market_intel.commodity_master_added (commodity_id)
SELECT commodity_id FROM ins
ON CONFLICT DO NOTHING;

-- 2. alias rows for the four spellings that had none
INSERT INTO public.commodity_alias (raw_name, commodity_id, match_rule, norm_key, updated_at)
SELECT v.raw_name, m.commodity_id, 'manual', public.fpi_norm(v.raw_name), now()
  FROM (VALUES
          ('Avocado',               'Avocado'),
          ('Khandsari (Desi Khand)', 'Khandsari (Desi Khand)'),
          ('Rayee',                 'Mustard'),
          ('Strawberry',            'Strawberry')
       ) AS v (raw_name, master_name)
  JOIN public.commodity_master m
    ON m.commodity_norm = public.fpi_norm(v.master_name)
ON CONFLICT (raw_name) DO UPDATE
   SET commodity_id = EXCLUDED.commodity_id,
       match_rule   = 'manual',
       norm_key     = EXCLUDED.norm_key,
       updated_at   = now();

-- 3. category, one row per commodity_id
CREATE TEMP TABLE IF NOT EXISTS k2_cat (
    commodity_name text, n_rows bigint, agmarknet_name text, cmdt_group_id integer,
    agmarknet_group text, proposed_category text, match text
) ON COMMIT DROP;
TRUNCATE k2_cat;

\copy k2_cat (commodity_name, n_rows, agmarknet_name, cmdt_group_id, agmarknet_group, proposed_category, match) FROM 'db/migrations/021_commodity_category.csv' WITH (FORMAT csv, HEADER true)

INSERT INTO market_intel.commodity_category
       (commodity_id, category, agmarknet_group, source_rows)
SELECT DISTINCT ON (r.commodity_id)
       r.commodity_id, r.category, r.agmarknet_group, r.n_rows
  FROM (SELECT a.commodity_id, c.proposed_category AS category,
               c.agmarknet_group, c.n_rows
          FROM k2_cat c
          JOIN public.commodity_alias a ON a.raw_name = c.commodity_name) r
 ORDER BY r.commodity_id, r.n_rows DESC, r.category
ON CONFLICT (commodity_id) DO UPDATE
   SET category        = EXCLUDED.category,
       agmarknet_group = EXCLUDED.agmarknet_group,
       source_rows     = EXCLUDED.source_rows,
       updated_at      = now();

-- ------------------------------------------------------------------ views ---

CREATE OR REPLACE VIEW market_intel.v_commodity_identity_review AS
SELECT m.commodity_id,
       m.canonical_name,
       c.category,
       c.agmarknet_group,
       c.source_rows,
       (SELECT count(*) FROM public.commodity_alias a
         WHERE a.commodity_id = m.commodity_id) AS spellings
  FROM public.commodity_master m
  LEFT JOIN market_intel.commodity_category c USING (commodity_id)
 WHERE m.is_active;

COMMENT ON VIEW market_intel.v_commodity_identity_review IS
    'R7: every active commodity with its category and how many price spellings '
    'map to it. category IS NULL means the CSV had no row — review item, not '
    'a bug. Unmapped spellings are in v_price_identity_quarantine (022).';

CREATE OR REPLACE VIEW market_intel.v_commodity_id_collisions AS
SELECT m.canonical_name, count(DISTINCT m.commodity_id) AS ids,
       string_agg(m.commodity_id::text, ',' ORDER BY m.commodity_id) AS id_list
  FROM public.commodity_master m
 GROUP BY 1
HAVING count(DISTINCT m.commodity_id) > 1;

COMMENT ON VIEW market_intel.v_commodity_id_collisions IS
    'R7 duplicate check: one commodity spread over several commodity_ids. '
    'Expect 0 rows; anything here is a master-data decision, not a bug.';

COMMIT;
