-- K1 / R6 — variety normalisation collapse. Read-only.
\set ON_ERROR_STOP on
\timing on
set work_mem = '256MB';

with v as materialized (
  select coalesce(nullif(btrim(variety),''),'(blank)') as raw_variety,
         btrim(regexp_replace(regexp_replace(lower(coalesce(variety,'')),
               '[^a-z0-9]+', ' ', 'g'), ' +', ' ', 'g')) as norm_variety,
         count(*) as n,
         count(distinct commodity_name) as n_commodities
    from market_intel.mandi_prices
   group by 1,2
)
select (select count(*) from v) as raw_varieties,
       (select count(*) from (select distinct norm_variety from v) x) as norm_varieties,
       (select count(*) from (select raw_variety from v group by 1 having count(*) > 1) y) as raw_names_with_multiple_norms;

\echo '== 1. raw varieties that collapse into one normalised form'
with v as (
  select coalesce(nullif(btrim(variety),''),'(blank)') as raw_variety,
         btrim(regexp_replace(regexp_replace(lower(coalesce(variety,'')),
               '[^a-z0-9]+', ' ', 'g'), ' +', ' ', 'g')) as norm_variety,
         count(*) as n
    from market_intel.mandi_prices group by 1,2
)
select norm_variety, count(*) as spellings, sum(n) as rows,
       string_agg(raw_variety, ' | ' order by n desc) as raw_forms
  from v group by 1 having count(*) > 1 order by sum(n) desc limit 25;

\echo '== 2. variety row counts, top 30 raw values'
select coalesce(nullif(btrim(variety),''),'(blank)') as variety, count(*) as rows,
       round(100.0*count(*)/sum(count(*)) over (), 2) as pct
  from market_intel.mandi_prices group by 1 order by 2 desc limit 30;

\echo '== 3. how many varieties per commodity'
select n_varieties, count(*) as commodities
  from (select commodity_name, count(distinct variety) as n_varieties
          from market_intel.mandi_prices group by 1) x
 group by 1 order by 1;
