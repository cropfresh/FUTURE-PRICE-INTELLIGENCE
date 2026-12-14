-- K2 idempotency snapshot — everything the migrations own, in one row.
-- Created after pass 1 as pg_temp.k2_snap, rebuilt after pass 2 as k2_snap2.
DROP TABLE IF EXISTS pg_temp.k2_snap;
CREATE TEMP TABLE k2_snap ON COMMIT DROP AS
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
