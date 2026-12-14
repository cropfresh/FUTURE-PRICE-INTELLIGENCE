-- 022_price_identity_view.up.sql — R1/R5/R6: the identity view.
--
-- market_intel.v_mandi_prices_clean is what every later step should read. It
-- keeps the 14 original columns in their original order and position, then adds
-- the identity columns:
--
--   market_id     via market_alias (NULL = spelling not mapped: see the
--                 quarantine view)
--   commodity_id  via commodity_alias
--   variety_std   fpi_norm(variety); NULL for 'Other'/'others'/blank, because a
--                 fake variety is worse than a known-unknown (R6)
--   grade_std     fpi_norm(grade), raw grade kept beside it
--   grade_group   FAQ and Local are one family (R5: the label swapped in Nov
--                 2025 and the two never coexist), map in grade_group_map
--   is_price_clean the old view's predicate, as a column
--
-- The old view also DROPPED bad-price rows. A view that drops rows cannot be
-- used for the "no row lost" check, so the predicate is now a column:
--   * v_mandi_prices_clean        — every row, with is_price_clean
--   * v_mandi_prices_price_clean  — exactly the old view's row set
-- Nothing filtered anything else: the old view had no other WHERE clause.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/022_price_identity_view.up.sql
\set ON_ERROR_STOP on

BEGIN;

-- ------------------------------------------------------------ grade map ---

CREATE TABLE IF NOT EXISTS market_intel.grade_group_map (
    grade_norm  text PRIMARY KEY,     -- public.fpi_norm(grade)
    grade_group text NOT NULL,
    note        text
);
COMMENT ON TABLE market_intel.grade_group_map IS
    'R5 grade family map. FAQ+Local share one group: the label swapped in Nov '
    '2025 (FAQ 50%->25%, Local 0%->53%) and the two never coexist.';

INSERT INTO market_intel.grade_group_map (grade_norm, grade_group, note) VALUES
    ('faq',              'faq_local', 'the old label'),
    ('local',            'faq_local', 'the new label for the same grade'),
    ('td 1(faq)',        'faq_local', 'fpi_norm drops the space before the bracket'),
    ('td 3(faq)',        'faq_local', NULL),
    ('non-faq',          'non_faq',   NULL),
    ('td 4(non-faq)',    'non_faq',   NULL),
    ('td 5(non-faq)',    'non_faq',   NULL),
    ('small',            'size',      NULL),
    ('medium',           'size',      NULL),
    ('large',            'size',      NULL),
    ('grade a',          'letter',    NULL),
    ('grade b',          'letter',    NULL),
    ('grade c',          'letter',    NULL),
    ('grade range-1',    'range_ref', NULL),
    ('grade range-2',    'range_ref', NULL),
    ('grade range-3',    'range_ref', NULL),
    ('ref grade-1',      'range_ref', NULL),
    ('ref grade-2',      'range_ref', NULL)
ON CONFLICT (grade_norm) DO UPDATE
   SET grade_group = EXCLUDED.grade_group,
       note        = EXCLUDED.note;

-- ------------------------------------------------------------------ view ---

CREATE OR REPLACE VIEW market_intel.v_mandi_prices_clean AS
SELECT p.id,
       p.state_name,
       p.district_name,
       p.market_name,
       p.commodity_name,
       p.variety,
       p.grade,
       p.arrival_date,
       p.min_price,
       p.max_price,
       p.modal_price,
       p.arrivals_tonnes,
       p.source_file,
       p.loaded_at,
       ma.market_id,
       ca.commodity_id,
       CASE WHEN public.fpi_norm(p.variety) IN ('', 'other', 'others')
            THEN NULL
            ELSE public.fpi_norm(p.variety) END                AS variety_std,
       public.fpi_norm(p.grade)                                AS grade_std,
       coalesce(gg.grade_group, 'other')                       AS grade_group,
       (p.modal_price > 0
        AND (p.min_price IS NULL OR p.max_price IS NULL OR p.min_price <= p.max_price)
        AND NOT EXISTS (SELECT 1 FROM market_intel.price_quarantine q
                         WHERE q.row_id = p.id AND q.reason = 'price_spike')) AS is_price_clean
  FROM market_intel.mandi_prices p
  LEFT JOIN market_intel.market_alias ma
         ON ma.state_name = p.state_name AND ma.raw_name = p.market_name
  LEFT JOIN public.commodity_alias ca ON ca.raw_name = p.commodity_name
  LEFT JOIN market_intel.grade_group_map gg ON gg.grade_norm = public.fpi_norm(p.grade);

COMMENT ON VIEW market_intel.v_mandi_prices_clean IS
    'R1 identity view: every mandi_prices row plus market_id, commodity_id, '
    'variety_std, grade_std, grade_group, is_price_clean. No row is dropped; '
    'filter with is_price_clean for the old behaviour.';

CREATE OR REPLACE VIEW market_intel.v_mandi_prices_price_clean AS
SELECT v.*
  FROM market_intel.v_mandi_prices_clean v
 WHERE v.is_price_clean;

COMMENT ON VIEW market_intel.v_mandi_prices_price_clean IS
    'The row set the old v_mandi_prices_clean returned: modal_price > 0, '
    'min_price <= max_price, not a price_spike quarantine row.';

CREATE OR REPLACE VIEW market_intel.v_price_identity_quarantine AS
SELECT p.id,
       p.state_name, p.district_name, p.market_name,
       p.commodity_name, p.variety, p.grade, p.arrival_date,
       CASE WHEN ma.market_id IS NULL THEN 'market'
            WHEN ca.commodity_id IS NULL THEN 'commodity'
       END AS reason
  FROM market_intel.mandi_prices p
  LEFT JOIN market_intel.market_alias ma
         ON ma.state_name = p.state_name AND ma.raw_name = p.market_name
  LEFT JOIN public.commodity_alias ca ON ca.raw_name = p.commodity_name
 WHERE ma.market_id IS NULL
    OR ca.commodity_id IS NULL;

COMMENT ON VIEW market_intel.v_price_identity_quarantine IS
    'R1/R3: rows that could not be given a market_id or commodity_id, with the '
    'reason. Expect 0 rows; anything here means a new spelling appeared.';

COMMIT;
