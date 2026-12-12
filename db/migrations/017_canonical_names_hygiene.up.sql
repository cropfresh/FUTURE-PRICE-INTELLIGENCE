-- 017 — Phase 2: name canonicalization, price hygiene, calendar gap ledger.
--
-- Adds the alias/enforcement layer that keeps one spelling per commodity and
-- per state, the row-level price quarantine ledger, arrival-availability
-- flags and the calendar gap ledger that separates upstream absence from
-- ingestion failures.
--
-- Idempotent: every statement is IF NOT EXISTS / ON CONFLICT / CREATE OR
-- REPLACE. One targeted backfill rewrites only rows whose spelling differs
-- from the canonical form (collisions on uq_mandi_price_record are skipped and
-- left untouched), and every rewrite is pre-imaged in
-- market_intel.name_rewrite_log so 017_*.down.sql can restore it exactly.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/017_canonical_names_hygiene.up.sql
--
\set ON_ERROR_STOP on

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. Name masters: state_alias, commodity_alias (extended), location_alias
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.state_alias (
    raw_name   text PRIMARY KEY,
    state_name text NOT NULL,
    norm_key   text NOT NULL,
    -- exact      raw already equals the canonical spelling
    -- normalized differs only by case/space/punctuation
    -- manual     curated correction (misspelling or renamed state)
    -- test_data  known test/junk value; kept, never mapped onto a real state
    -- unmapped   no canonical form known: reported as a data-quality failure
    match_rule text NOT NULL DEFAULT 'exact'
               CHECK (match_rule IN ('exact', 'normalized', 'manual', 'test_data', 'unmapped')),
    is_test    boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_state_alias_norm ON public.state_alias (norm_key);

ALTER TABLE public.commodity_alias ADD COLUMN IF NOT EXISTS norm_key text;
ALTER TABLE public.commodity_alias ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
UPDATE public.commodity_alias
   SET norm_key = public.fpi_norm(raw_name)
 WHERE norm_key IS DISTINCT FROM public.fpi_norm(raw_name);

CREATE INDEX IF NOT EXISTS idx_commodity_alias_norm ON public.commodity_alias (norm_key);

CREATE TABLE IF NOT EXISTS public.location_alias (
    kind           text NOT NULL CHECK (kind IN ('district', 'market')),
    state_name     text NOT NULL,
    state_norm     text NOT NULL,
    raw_name       text NOT NULL,
    canonical_name text NOT NULL,
    norm_key       text NOT NULL,
    match_rule     text NOT NULL DEFAULT 'normalized'
                   CHECK (match_rule IN ('exact', 'normalized', 'manual')),
    updated_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, state_name, raw_name)
);

CREATE INDEX IF NOT EXISTS idx_location_alias_lookup
    ON public.location_alias (kind, state_norm, norm_key);

-- ---------------------------------------------------------------------------
-- 2. mandi_geo link ledger: one row per (state, district, market) triple, so
--    unmatched names are tracked explicitly instead of vanishing in a join.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS public.mandi_geo_link (
    state_name    text NOT NULL,
    district_name text NOT NULL,
    market_name   text NOT NULL,
    geo_state     text,
    geo_district  text,
    geo_mandi     text,
    lat           double precision,
    lon           double precision,
    matched       boolean NOT NULL,
    -- exact | normalized | unmatched_geo_state | unmatched_geo_mandi
    match_method  text NOT NULL,
    row_count     bigint NOT NULL DEFAULT 0,
    refreshed_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (state_name, district_name, market_name)
);

CREATE INDEX IF NOT EXISTS idx_mandi_geo_link_unmatched
    ON public.mandi_geo_link (matched, state_name);

-- ---------------------------------------------------------------------------
-- 3. Rewrite pre-image log (reversibility for the 017 backfill)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.name_rewrite_log (
    log_id       bigserial PRIMARY KEY,
    table_name   text NOT NULL,
    row_id       bigint NOT NULL,
    column_name  text NOT NULL,
    old_value    text,
    new_value    text,
    run_id       text NOT NULL,
    rewritten_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (table_name, row_id, column_name)
);

-- ---------------------------------------------------------------------------
-- 4. Price quarantine ledger: rows are flagged, never deleted or rewritten.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.price_quarantine (
    quarantine_id  bigserial PRIMARY KEY,
    row_id         bigint NOT NULL,
    arrival_date   date NOT NULL,
    state_name     text,
    district_name  text,
    market_name    text,
    commodity_name text,
    variety        text,
    grade          text,
    min_price      numeric,
    max_price      numeric,
    modal_price    numeric,
    -- non_positive_price   modal_price <= 0
    -- min_gt_max           min_price > max_price
    -- modal_outside_range  modal_price outside [min_price, max_price]
    -- price_spike          robust z > 6 against the trailing 180-day median/MAD
    reason         text NOT NULL
                   CHECK (reason IN ('non_positive_price', 'min_gt_max',
                                     'modal_outside_range', 'price_spike')),
    detail         jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_id         text,
    detected_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (row_id, reason)
);

CREATE INDEX IF NOT EXISTS idx_price_quarantine_reason_date
    ON market_intel.price_quarantine (reason, arrival_date);
CREATE INDEX IF NOT EXISTS idx_price_quarantine_series
    ON market_intel.price_quarantine (commodity_name, state_name, market_name, arrival_date);

-- Reads for features/APIs: rows that survived the hygiene rules. Everything
-- excluded here stays visible in mandi_prices and in price_quarantine.
CREATE OR REPLACE VIEW market_intel.v_mandi_prices_clean AS
SELECT p.*
  FROM market_intel.mandi_prices p
 WHERE p.modal_price > 0
   AND (p.min_price IS NULL OR p.max_price IS NULL OR p.min_price <= p.max_price)
   AND NOT EXISTS (
        SELECT 1 FROM market_intel.price_quarantine q
         WHERE q.row_id = p.id AND q.reason = 'price_spike');

-- ---------------------------------------------------------------------------
-- 5. Arrival availability: arrivals_tonnes is only ever NULL or positive.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.arrival_availability (
    state_name             text NOT NULL,
    district_name          text NOT NULL,
    market_name            text NOT NULL,
    commodity_name         text NOT NULL,
    first_date             date,
    last_date              date,
    observed_days          integer NOT NULL,
    arrivals_days          integer NOT NULL,
    arrivals_coverage_pct  numeric(5, 2),
    has_arrivals           boolean NOT NULL,
    run_id                 text,
    computed_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (state_name, district_name, market_name, commodity_name)
);

-- ---------------------------------------------------------------------------
-- 6. Calendar gap ledger + the feed-coverage view it classifies against
-- ---------------------------------------------------------------------------

-- Every day an ingestion attempt (or a completed year backfill) claims to have
-- asked the source for. A gap date that this view covers was seen by the
-- pipeline and came back empty -> upstream_gap; a date it does not cover has
-- no evidence the pipeline ever asked -> ingest_gap.
CREATE OR REPLACE VIEW market_intel.v_feed_coverage AS
WITH attempts AS (
    SELECT gs::date AS day,
           'live_run:' || l.run_id::text AS source,
           coalesce(l.status, 'error') = 'ok' AS succeeded
      FROM market_intel.daily_import_log l,
           generate_series(l.date_from::timestamp, l.date_to::timestamp,
                           interval '1 day') gs
     WHERE l.date_from IS NOT NULL AND l.date_to IS NOT NULL
    UNION ALL
    SELECT gs::date,
           'feed_run:' || coalesce(s.phase, '') || ':' || coalesce(s.unit, ''),
           coalesce(s.status, 'error') <> 'error'
      FROM market_intel.daily_import_state s,
           generate_series(s.range_start::timestamp, s.range_end::timestamp,
                           interval '1 day') gs
     WHERE s.range_start IS NOT NULL AND s.range_end IS NOT NULL
    UNION ALL
    SELECT gs::date, 'backfill_hf:' || b.year, true
      FROM public.backfill_hf_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           make_date(b.year, 12, 31)::timestamp, interval '1 day') gs
    UNION ALL
    SELECT gs::date, 'backfill_mi:' || b.year, true
      FROM public.backfill_mi_state b,
           generate_series(make_date(b.year, 1, 1)::timestamp,
                           make_date(b.year, 12, 31)::timestamp, interval '1 day') gs
)
SELECT day,
       bool_or(succeeded) AS covered,
       min(source) FILTER (WHERE succeeded) AS coverage_source
  FROM attempts
 GROUP BY day;

CREATE TABLE IF NOT EXISTS market_intel.calendar_gaps (
    gap_id         bigserial PRIMARY KEY,
    state_name     text NOT NULL,
    district_name  text NOT NULL,
    market_name    text NOT NULL,
    commodity_name text NOT NULL,
    gap_start      date NOT NULL,
    gap_end        date NOT NULL,
    gap_days       integer NOT NULL CHECK (gap_days > 0),
    gap_class      text NOT NULL CHECK (gap_class IN ('upstream_gap', 'ingest_gap')),
    evidence       text NOT NULL,
    feed_days_covered integer NOT NULL DEFAULT 0,
    run_id         text,
    computed_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (state_name, district_name, market_name, commodity_name, gap_start, gap_end)
);

CREATE INDEX IF NOT EXISTS idx_calendar_gaps_class ON market_intel.calendar_gaps (gap_class, gap_start);
CREATE INDEX IF NOT EXISTS idx_calendar_gaps_series
    ON market_intel.calendar_gaps (commodity_name, state_name, market_name, gap_start);

-- ---------------------------------------------------------------------------
-- 7. Lineage + the registry the write-time trigger fills with unseen variants
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.hygiene_runs (
    run_id      text PRIMARY KEY,
    step        text NOT NULL,
    started_at  timestamptz NOT NULL,
    finished_at timestamptz,
    status      text NOT NULL DEFAULT 'running'
                CHECK (status IN ('running', 'ok', 'error')),
    stats       jsonb NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS market_intel.name_quarantine (
    kind        text NOT NULL CHECK (kind IN ('commodity', 'state')),
    raw_name    text NOT NULL,
    norm_key    text NOT NULL,
    first_seen  timestamptz NOT NULL DEFAULT now(),
    last_seen   timestamptz NOT NULL DEFAULT now(),
    occurrences bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (kind, raw_name)
);

-- ---------------------------------------------------------------------------
-- 8. Canonical lookup functions (single source of truth for SQL and Python)
-- ---------------------------------------------------------------------------

CREATE OR REPLACE FUNCTION public.fpi_canonical_state(raw text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        (SELECT sa.state_name FROM public.state_alias sa
          WHERE sa.raw_name = raw LIMIT 1),
        (SELECT sa.state_name FROM public.state_alias sa
          WHERE sa.norm_key = public.fpi_norm(raw) LIMIT 1),
        raw)
$$;

CREATE OR REPLACE FUNCTION public.fpi_canonical_commodity(raw text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        (SELECT cm.canonical_name
           FROM public.commodity_alias ca
           JOIN public.commodity_master cm ON cm.commodity_id = ca.commodity_id
          WHERE ca.norm_key = public.fpi_norm(raw) LIMIT 1),
        raw)
$$;

CREATE OR REPLACE FUNCTION public.fpi_canonical_location(kind text, st text, raw text)
RETURNS text LANGUAGE sql STABLE AS $$
    SELECT coalesce(
        (SELECT la.canonical_name FROM public.location_alias la
          WHERE la.kind = kind
            AND la.state_norm = public.fpi_norm(st)
            AND la.norm_key = public.fpi_norm(raw) LIMIT 1),
        raw)
$$;

-- NOTE: the write trigger deliberately does NOT rewrite district_name or
-- market_name through fpi_canonical_location. Phase 1 keeps the same mandi name
-- in two districts (Gazipur in Hapur vs Ghazipur) as distinct records, and a
-- name rewrite on write would silently merge or collide them. Those spellings
-- are recorded in public.location_alias and matched to mandi_geo by norm.

-- ---------------------------------------------------------------------------
-- 9. Seed the alias tables from the live vocabulary
-- ---------------------------------------------------------------------------

-- 9a. States: curated corrections first, then one row per raw spelling.
INSERT INTO public.state_alias (raw_name, state_name, norm_key, match_rule, is_test)
SELECT v.raw_name,
       CASE v.raw_name
            WHEN 'Chattisgarh'   THEN 'Chhattisgarh'
            WHEN 'Keralam'       THEN 'Kerala'
            WHEN 'Uttrakhand'    THEN 'Uttarakhand'
            WHEN 'NCT of Delhi'  THEN 'Delhi'
            ELSE v.raw_name
       END,
       public.fpi_norm(v.raw_name),
       CASE
            WHEN v.raw_name = 'ZZTestState' THEN 'test_data'
            WHEN v.raw_name IN ('Chattisgarh', 'Keralam', 'Uttrakhand', 'NCT of Delhi')
                 THEN 'manual'
            ELSE 'exact'
       END,
       v.raw_name = 'ZZTestState'
  FROM (SELECT DISTINCT state_name AS raw_name
          FROM market_intel.mandi_prices
         WHERE state_name IS NOT NULL) v
ON CONFLICT (raw_name) DO UPDATE
   SET state_name = EXCLUDED.state_name,
       norm_key   = EXCLUDED.norm_key,
       match_rule = EXCLUDED.match_rule,
       is_test    = EXCLUDED.is_test,
       updated_at = now();

-- The canonical store and the public store share one vocabulary; make sure a
-- spelling that only ever appeared in public.mandi_prices is mapped too.
INSERT INTO public.state_alias (raw_name, state_name, norm_key, match_rule, is_test)
SELECT v.raw_name,
       CASE v.raw_name
            WHEN 'Chattisgarh'   THEN 'Chhattisgarh'
            WHEN 'Keralam'       THEN 'Kerala'
            WHEN 'Uttrakhand'    THEN 'Uttarakhand'
            WHEN 'NCT of Delhi'  THEN 'Delhi'
            ELSE v.raw_name
       END,
       public.fpi_norm(v.raw_name),
       CASE
            WHEN v.raw_name = 'ZZTestState' THEN 'test_data'
            WHEN v.raw_name IN ('Chattisgarh', 'Keralam', 'Uttrakhand', 'NCT of Delhi')
                 THEN 'manual'
            ELSE 'exact'
       END,
       v.raw_name = 'ZZTestState'
  FROM (SELECT DISTINCT state AS raw_name
          FROM public.mandi_prices
         WHERE state IS NOT NULL) v
ON CONFLICT (raw_name) DO NOTHING;

-- The corrected spellings above (Chhattisgarh, Delhi, ...) may never appear in
-- the source itself and the master still carries the raw forms, so align the
-- master first: the rewrite pass writes master spellings into the store, and
-- every stored spelling needs an alias row of its own. district_master and
-- mandi_master reference state_id, so renaming in place keeps them linked.
UPDATE public.state_master
   SET state_name = 'Chhattisgarh',
       state_norm = public.fpi_norm('Chhattisgarh')
 WHERE state_name = 'Chattisgarh';

UPDATE public.state_master
   SET state_name = 'Delhi',
       state_norm = public.fpi_norm('Delhi')
 WHERE state_name = 'NCT of Delhi';

INSERT INTO public.state_alias (raw_name, state_name, norm_key, match_rule)
SELECT s.state_name, s.state_name, public.fpi_norm(s.state_name), 'exact'
  FROM public.state_master s
 WHERE NOT EXISTS (SELECT 1 FROM public.state_alias a
                    WHERE a.raw_name = s.state_name)
ON CONFLICT (raw_name) DO NOTHING;

-- 9b. Commodities. commodity_master.canonical_name is GENERATED ALWAYS AS
-- (commodity_name), and commodity_id has no default, so the master row for a
-- norm key is created with an explicit id and the most frequent spelling of
-- the canonical store. Every raw spelling then aliases onto that one row, which
-- is what makes "Ragi(Finger Millet)" and "Ragi (Finger Millet)" one series.
WITH spelled AS (
    SELECT commodity_name, count(*) AS n
      FROM market_intel.mandi_prices
     WHERE commodity_name IS NOT NULL
     GROUP BY 1
), canon AS (
    SELECT public.fpi_norm(commodity_name) AS norm_key,
           (array_agg(commodity_name ORDER BY n DESC, commodity_name))[1] AS display_name
      FROM spelled
     GROUP BY 1
), missing AS (
    SELECT c.norm_key, c.display_name
      FROM canon c
     WHERE NOT EXISTS (SELECT 1 FROM public.commodity_master m
                        WHERE m.commodity_norm = c.norm_key)
)
INSERT INTO public.commodity_master (commodity_name, commodity_norm)
SELECT display_name, norm_key
  FROM missing
ON CONFLICT DO NOTHING;

-- One alias row per raw spelling (both stores), pointing at its norm key's
-- master row. 'exact' when the spelling is the master's, 'normalized' when it
-- differs only by case/space/punctuation; nothing here needs a manual rule.
INSERT INTO public.commodity_alias (raw_name, commodity_id, norm_key, match_rule, updated_at)
SELECT v.raw_name,
       m.commodity_id,
       public.fpi_norm(v.raw_name),
       CASE WHEN v.raw_name = m.commodity_name THEN 'exact' ELSE 'normalized' END,
       now()
  FROM (SELECT commodity_name AS raw_name FROM market_intel.mandi_prices
         WHERE commodity_name IS NOT NULL
        UNION
        SELECT commodity FROM public.mandi_prices
         WHERE commodity IS NOT NULL) v
  JOIN public.commodity_master m
    ON m.commodity_norm = public.fpi_norm(v.raw_name)
ON CONFLICT (raw_name) DO UPDATE
   SET commodity_id = EXCLUDED.commodity_id,
       norm_key     = EXCLUDED.norm_key,
       match_rule   = EXCLUDED.match_rule,
       updated_at   = now();

-- What still resolves to no master row is registered, never silently renamed.
INSERT INTO market_intel.name_quarantine AS nq (kind, raw_name, norm_key, occurrences)
SELECT 'commodity', v.raw_name, public.fpi_norm(v.raw_name), 0
  FROM (SELECT DISTINCT commodity_name AS raw_name
          FROM market_intel.mandi_prices WHERE commodity_name IS NOT NULL) v
 WHERE NOT EXISTS (SELECT 1 FROM public.commodity_alias ca
                    WHERE ca.raw_name = v.raw_name)
ON CONFLICT (kind, raw_name) DO NOTHING;

-- 9c. Districts and markets: one canonical spelling per (state, norm key).
-- Recorded, not rewritten on write: Phase 1 keeps same-name mandis in different
-- districts as distinct records, so market/district spellings are documented
-- here and matched to mandi_geo by norm instead of being folded together.
WITH vocab AS (
    SELECT 'district' AS kind,
           coalesce(sa.state_name, p.state_name) AS state_name,
           p.district_name AS raw_name,
           count(*) AS n
      FROM market_intel.mandi_prices p
      LEFT JOIN public.state_alias sa ON sa.raw_name = p.state_name
     WHERE p.district_name IS NOT NULL
     GROUP BY 1, 2, 3
    UNION ALL
    SELECT 'market',
           coalesce(sa.state_name, p.state_name),
           p.market_name,
           count(*)
      FROM market_intel.mandi_prices p
      LEFT JOIN public.state_alias sa ON sa.raw_name = p.state_name
     WHERE p.market_name IS NOT NULL
     GROUP BY 1, 2, 3
), picked AS (
    SELECT kind, state_name, public.fpi_norm(raw_name) AS norm_key,
           (array_agg(raw_name ORDER BY n DESC, raw_name))[1] AS canonical_name
      FROM vocab
     WHERE raw_name <> ''
     GROUP BY kind, state_name, public.fpi_norm(raw_name)
)
INSERT INTO public.location_alias
       (kind, state_name, state_norm, raw_name, canonical_name, norm_key, match_rule)
SELECT v.kind,
       v.state_name,
       public.fpi_norm(v.state_name),
       v.raw_name,
       p.canonical_name,
       public.fpi_norm(v.raw_name),
       CASE WHEN v.raw_name = p.canonical_name THEN 'exact' ELSE 'normalized' END
  FROM vocab v
  JOIN picked p
    ON p.kind = v.kind
   AND p.state_name = v.state_name
   AND p.norm_key = public.fpi_norm(v.raw_name)
ON CONFLICT DO NOTHING;

-- ---------------------------------------------------------------------------
-- 10. Backfill: rewrite the spelling variants in the canonical store only.
--     Rows whose canonical form would collide on uq_mandi_price_record are
--     left untouched (the twin already carries the canonical spelling) and
--     every rewrite is pre-imaged in name_rewrite_log.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS market_intel.name_map_017 (
    column_name text NOT NULL,
    old_value   text NOT NULL,
    new_value   text NOT NULL,
    PRIMARY KEY (column_name, old_value)
);

INSERT INTO market_intel.name_map_017 (column_name, old_value, new_value)
SELECT 'commodity_name', ca.raw_name, cm.canonical_name
  FROM public.commodity_alias ca
  JOIN public.commodity_master cm ON cm.commodity_id = ca.commodity_id
 WHERE ca.raw_name <> cm.canonical_name
ON CONFLICT DO NOTHING;

INSERT INTO market_intel.name_map_017 (column_name, old_value, new_value)
SELECT 'state_name', sa.raw_name, sa.state_name
  FROM public.state_alias sa
 WHERE sa.raw_name <> sa.state_name
ON CONFLICT DO NOTHING;

DO $$
DECLARE
    v_col text;
    v_log bigint;
BEGIN
    -- One pass per column: a single scan of the store, hash-joined to the small
    -- name map. The NOT EXISTS guard compares against uq_mandi_price_record with
    -- NULL-safe equality, so a row whose canonical twin already exists is left
    -- as it is instead of breaking the constraint.
    FOR v_col IN SELECT DISTINCT column_name FROM market_intel.name_map_017 LOOP
        EXECUTE format($f$
            WITH upd AS (
                UPDATE market_intel.mandi_prices p
                   SET %1$I = m.new_value
                  FROM market_intel.name_map_017 m
                 WHERE m.column_name = %1$L
                   AND p.%1$I = m.old_value
                   AND NOT EXISTS (
                       SELECT 1 FROM market_intel.mandi_prices b
                        WHERE b.%1$I = m.new_value
                          AND b.arrival_date = p.arrival_date
                          AND coalesce(b.state_name, '')    = coalesce(p.state_name, '')
                          AND coalesce(b.district_name, '') = coalesce(p.district_name, '')
                          AND coalesce(b.market_name, '')   = coalesce(p.market_name, '')
                          AND coalesce(b.commodity_name, '')= coalesce(p.commodity_name, '')
                          AND coalesce(b.variety, '')       = coalesce(p.variety, '')
                          AND coalesce(b.grade, '')         = coalesce(p.grade, '')
                          AND coalesce(b.source_file, '')   = coalesce(p.source_file, ''))
                RETURNING p.id AS row_id, m.old_value, m.new_value)
            INSERT INTO market_intel.name_rewrite_log
                   (table_name, row_id, column_name, old_value, new_value, run_id)
            SELECT 'market_intel.mandi_prices', row_id, %1$L, old_value, new_value, '017'
              FROM upd
            ON CONFLICT (table_name, row_id, column_name) DO NOTHING
        $f$, v_col);
        GET DIAGNOSTICS v_log = ROW_COUNT;
        RAISE NOTICE '017: % rewritten, pre-imaged % rows', v_col, v_log;
    END LOOP;
END $$;

DROP TABLE IF EXISTS market_intel.name_map_017;

-- ---------------------------------------------------------------------------
-- 11. Enforce it on write: arrivals 0 -> NULL, names -> canonical, unseen
--     variants registered in name_quarantine.
-- ---------------------------------------------------------------------------

ALTER TABLE market_intel.mandi_prices
    DROP CONSTRAINT IF EXISTS ck_mandi_prices_arrivals_positive;
ALTER TABLE market_intel.mandi_prices
    ADD CONSTRAINT ck_mandi_prices_arrivals_positive
    CHECK (arrivals_tonnes IS NULL OR arrivals_tonnes > 0) NOT VALID;
ALTER TABLE market_intel.mandi_prices
    VALIDATE CONSTRAINT ck_mandi_prices_arrivals_positive;

CREATE OR REPLACE FUNCTION market_intel.fpi_normalize_prices()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_raw_commodity text := NEW.commodity_name;
    v_raw_state     text := NEW.state_name;
BEGIN
    NEW.state_name     := public.fpi_canonical_state(NEW.state_name);
    NEW.commodity_name := public.fpi_canonical_commodity(NEW.commodity_name);
    NEW.arrivals_tonnes := NULLIF(NEW.arrivals_tonnes, 0);

    IF TG_OP = 'INSERT' THEN
        IF v_raw_commodity IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.commodity_alias ca
                 WHERE ca.norm_key = public.fpi_norm(v_raw_commodity)) THEN
            INSERT INTO market_intel.name_quarantine AS nq
                   (kind, raw_name, norm_key, occurrences)
            VALUES ('commodity', v_raw_commodity, public.fpi_norm(v_raw_commodity), 1)
            ON CONFLICT (kind, raw_name) DO UPDATE
               SET last_seen = now(), occurrences = nq.occurrences + 1;
        END IF;
        IF v_raw_state IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM public.state_alias sa
                 WHERE sa.norm_key = public.fpi_norm(v_raw_state)) THEN
            INSERT INTO market_intel.name_quarantine AS nq
                   (kind, raw_name, norm_key, occurrences)
            VALUES ('state', v_raw_state, public.fpi_norm(v_raw_state), 1)
            ON CONFLICT (kind, raw_name) DO UPDATE
               SET last_seen = now(), occurrences = nq.occurrences + 1;
        END IF;
    END IF;

    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS trg_fpi_normalize_prices ON market_intel.mandi_prices;
CREATE TRIGGER trg_fpi_normalize_prices
    BEFORE INSERT OR UPDATE ON market_intel.mandi_prices
    FOR EACH ROW EXECUTE FUNCTION market_intel.fpi_normalize_prices();

ANALYZE market_intel.mandi_prices;

COMMIT;
