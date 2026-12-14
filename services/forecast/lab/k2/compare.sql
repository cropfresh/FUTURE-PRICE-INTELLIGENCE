-- K2 idempotency check — rebuild the snapshot and compare it field by field.
-- Raises (and so fails the run) if a second pass changed anything.
\pset footer off
DROP TABLE IF EXISTS pg_temp.k2_snap2;
CREATE TEMP TABLE k2_snap2 ON COMMIT DROP AS
SELECT (SELECT count(*) FROM market_intel.mandi_prices)                       AS prices,
       (SELECT coalesce(sum(id), 0) FROM market_intel.mandi_prices)          AS price_id_sum,
       (SELECT count(*) FROM market_intel.mandi_prices_dupe_archive)         AS dupe_rows,
       (SELECT count(*) FROM market_intel.market_alias)                      AS alias_rows,
       (SELECT md5(string_agg(a.state_name || '~' || a.raw_name || '~' ||
                              a.market_id || '~' || a.match_rule, '|'
                              ORDER BY a.state_name, a.raw_name))
          FROM market_intel.market_alias a)                                  AS alias_hash,
       (SELECT count(*) FROM market_intel.market_master)                     AS master_rows,
       (SELECT md5(string_agg(m.market_id || '~' || m.state_name || '~' ||
                              m.market_name, '|' ORDER BY m.market_id))
          FROM market_intel.market_master m)                                 AS master_hash,
       (SELECT count(*) FROM market_intel.market_merge_evidence)             AS evidence_rows,
       (SELECT md5(string_agg(e.verdict, ',' ORDER BY e.state_name, e.old_name,
                              e.new_name))
          FROM market_intel.market_merge_evidence e)                         AS evidence_hash,
       (SELECT count(*) FROM market_intel.commodity_category)                AS category_rows,
       (SELECT count(*) FROM public.commodity_alias)                         AS commodity_alias_rows,
       (SELECT count(*) FROM public.commodity_master)                        AS commodity_master_rows,
       (SELECT count(*) FROM market_intel.grade_group_map)                   AS grade_map_rows;

\echo '== 8. idempotency: pass 1 vs pass 2'
SELECT a.prices AS prices_1, b.prices AS prices_2,
       a.alias_rows AS aliases_1, b.alias_rows AS aliases_2,
       a.master_rows AS masters_1, b.master_rows AS masters_2,
       a.evidence_rows AS evidence_1, b.evidence_rows AS evidence_2,
       (a.alias_hash = b.alias_hash AND a.master_hash = b.master_hash
        AND a.evidence_hash = b.evidence_hash) AS hashes_equal
  FROM k2_snap a, k2_snap2 b;

DO $do$
DECLARE
    x    k2_snap;
    y    k2_snap2;
    diff text[] := '{}';
BEGIN
    SELECT * INTO x FROM k2_snap;
    SELECT * INTO y FROM k2_snap2;

    IF x.prices            <> y.prices            THEN diff := diff || format('prices %s -> %s', x.prices, y.prices); END IF;
    IF x.price_id_sum      <> y.price_id_sum      THEN diff := diff || format('sum(id) %s -> %s', x.price_id_sum, y.price_id_sum); END IF;
    IF x.dupe_rows         <> y.dupe_rows         THEN diff := diff || format('archive %s -> %s', x.dupe_rows, y.dupe_rows); END IF;
    IF x.alias_rows        <> y.alias_rows        THEN diff := diff || format('alias rows %s -> %s', x.alias_rows, y.alias_rows); END IF;
    IF x.alias_hash        <> y.alias_hash        THEN diff := diff || 'alias content changed'::text; END IF;
    IF x.master_rows       <> y.master_rows       THEN diff := diff || format('master rows %s -> %s', x.master_rows, y.master_rows); END IF;
    IF x.master_hash       <> y.master_hash       THEN diff := diff || 'master content changed'::text; END IF;
    IF x.evidence_rows     <> y.evidence_rows     THEN diff := diff || format('evidence rows %s -> %s', x.evidence_rows, y.evidence_rows); END IF;
    IF x.evidence_hash     <> y.evidence_hash     THEN diff := diff || 'merge verdicts changed'::text; END IF;
    IF x.category_rows     <> y.category_rows     THEN diff := diff || format('categories %s -> %s', x.category_rows, y.category_rows); END IF;
    IF x.commodity_alias_rows <> y.commodity_alias_rows THEN diff := diff || format('commodity aliases %s -> %s', x.commodity_alias_rows, y.commodity_alias_rows); END IF;
    IF x.commodity_master_rows <> y.commodity_master_rows THEN diff := diff || format('commodity master %s -> %s', x.commodity_master_rows, y.commodity_master_rows); END IF;
    IF x.grade_map_rows    <> y.grade_map_rows    THEN diff := diff || format('grade map %s -> %s', x.grade_map_rows, y.grade_map_rows); END IF;

    IF array_length(diff, 1) > 0 THEN
        RAISE EXCEPTION 'NOT idempotent: %', array_to_string(diff, '; ');
    END IF;
    RAISE NOTICE 'PASS idempotent: 13 checks, second pass changed nothing';
END
$do$;
