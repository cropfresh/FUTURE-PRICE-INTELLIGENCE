-- K2 assertions — R1-R8 acceptance checks, read-only.
-- Sourced by run_k2.sh between the two passes and safe to run after a real
-- apply (K3). Every check prints the number it measured next to PASS/FAIL.
\pset footer off

\echo ''
\echo '== 1. duplicates by 7-column business key (R2)'
SELECT count(*) AS dup_keys,
       CASE WHEN count(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS verdict
  FROM (SELECT 1
          FROM market_intel.mandi_prices
         GROUP BY state_name, district_name, market_name, arrival_date,
                  commodity_name, variety, grade
        HAVING count(*) > 1) d;

\echo '== 1b. archive ledger (R2)'
SELECT dedupe_reason, count(*) AS rows, count(DISTINCT kept_id) AS kept
  FROM market_intel.mandi_prices_dupe_archive
 GROUP BY 1 ORDER BY 1;

\echo '== 2. no row lost to the view (R1)'
SELECT (SELECT count(*) FROM market_intel.mandi_prices)            AS rows_table,
       (SELECT count(*) FROM market_intel.v_mandi_prices_clean)    AS rows_view,
       CASE WHEN (SELECT count(*) FROM market_intel.mandi_prices)
               = (SELECT count(*) FROM market_intel.v_mandi_prices_clean)
            THEN 'PASS' ELSE 'FAIL' END                            AS verdict;

\echo '== 3. unmapped rows (R1)'
SELECT count(*) AS unmapped_rows,
       round(100.0 * count(*) / (SELECT count(*) FROM market_intel.mandi_prices), 4) AS pct,
       CASE WHEN 100.0 * count(*) / (SELECT count(*) FROM market_intel.mandi_prices) < 0.1
            THEN 'PASS' ELSE 'FAIL' END AS verdict
  FROM market_intel.v_price_identity_quarantine;

\echo '  3b. quarantine rows by reason'
SELECT reason, count(*) FROM market_intel.v_price_identity_quarantine GROUP BY 1 ORDER BY 2 DESC;

\echo '== 4. cross-state merges (R3)'
SELECT count(*) AS aliases_in_another_state,
       CASE WHEN count(*) = 0 THEN 'PASS' ELSE 'FAIL' END AS verdict
  FROM market_intel.market_alias a
  JOIN market_intel.market_master m USING (market_id)
 WHERE m.state_name <> a.state_name;

\echo '== 5. the 11 high-volume J2 markets, Oct 2025 - Jan 2026 (R3)'
WITH j2 (base_norm) AS (VALUES ('azadpur'), ('palakkad'), ('lucknow'), ('pune'),
                               ('mumbai'), ('saharanpur'), ('gorakhpur'), ('manjeri'),
                               ('aligarh'), ('pratapgarh'), ('jalandhar city jalandhar')),
ids AS (SELECT a.base_norm, a.market_id,
               string_agg(a.raw_name, ' | ' ORDER BY a.raw_name) AS names
          FROM market_intel.market_alias a
          JOIN j2 USING (base_norm)
         GROUP BY 1, 2),
mon AS (SELECT a.base_norm, a.market_id,
               array_agg(DISTINCT to_char(p.arrival_date, 'YYYY-MM') ORDER BY to_char(p.arrival_date, 'YYYY-MM')) AS months
          FROM market_intel.mandi_prices p
          JOIN market_intel.market_alias a
            ON a.state_name = p.state_name AND a.raw_name = p.market_name
         WHERE p.arrival_date BETWEEN date '2025-09-01' AND date '2026-02-28'
           AND a.base_norm IN (SELECT base_norm FROM j2)
         GROUP BY 1, 2)
SELECT i.base_norm,
       count(*) OVER (PARTITION BY i.base_norm) AS n_identities,
       i.names,
       m.months,
       CASE WHEN m.months @> ARRAY['2025-10', '2025-11', '2025-12', '2026-01']
            THEN 'PASS' ELSE 'FAIL' END AS verdict
  FROM ids i
  LEFT JOIN mon m ON m.base_norm = i.base_norm AND m.market_id = i.market_id
 ORDER BY i.base_norm, i.market_id;

\echo '== 6. market identity sizes (R3)'
SELECT (SELECT count(*) FROM market_intel.market_alias)  AS aliases,
       (SELECT count(*) FROM market_intel.market_master) AS identities,
       (SELECT count(*) FROM market_intel.market_alias WHERE match_rule = 'merged') AS merged_aliases;

\echo '  6b. merge verdicts (R3)'
SELECT verdict, count(*) FROM market_intel.market_merge_evidence GROUP BY 1 ORDER BY 2 DESC;

\echo '== 7. commodity coverage and category (R7)'
SELECT (SELECT count(*) FROM public.commodity_alias) AS aliases,
       (SELECT count(DISTINCT commodity_name) FROM market_intel.mandi_prices) AS spellings,
       (SELECT count(*) FROM market_intel.commodity_category) AS categorised,
       (SELECT count(*) FROM market_intel.v_commodity_id_collisions) AS id_collisions;
