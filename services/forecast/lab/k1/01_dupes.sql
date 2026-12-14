-- K1 / R2 — duplicate business-key audit (read-only; temp table only, dropped on exit).
-- Business key: (state_name, district_name, market_name, arrival_date,
--                commodity_name, variety, grade)
-- Run: psql "$DATABASE_URL" -f services/forecast/lab/k1/01_dupes.sql
\set ON_ERROR_STOP on
\timing on
set work_mem = '256MB';
set max_parallel_workers_per_gather = 4;

drop table if exists pg_temp.k1_dupe;
create temp table k1_dupe as
select state_name, district_name, market_name, commodity_name, variety, grade,
       arrival_date,
       count(*)                                   as n,
       min(id)                                    as keep_id,
       count(distinct (min_price, max_price, modal_price, arrivals_tonnes)) as nd,
       count(distinct source_file)                as n_sources,
       min(loaded_at)                             as first_loaded,
       max(loaded_at)                             as last_loaded,
       array_agg(distinct source_file)            as files
  from market_intel.mandi_prices
 group by 1,2,3,4,5,6,7
having count(*) > 1;

analyze pg_temp.k1_dupe;

\echo '== 1. totals'
select count(*) as groups, sum(n - 1) as extra_rows, max(n) as max_rows_per_group,
       count(*) filter (where nd = 1) as groups_prices_identical,
       count(*) filter (where nd > 1) as groups_prices_differ,
       count(*) filter (where n_sources = 1) as groups_single_source
  from pg_temp.k1_dupe;

\echo '== 2. identical-price groups by arrival year'
select date_trunc('year', arrival_date)::date as yr,
       count(*) as groups, sum(n - 1) as extra_rows
  from pg_temp.k1_dupe where nd = 1 group by 1 order by 1;

\echo '== 3. differing-price groups by arrival year'
select date_trunc('year', arrival_date)::date as yr,
       count(*) as groups, sum(n - 1) as extra_rows
  from pg_temp.k1_dupe where nd > 1 group by 1 order by 1;

\echo '== 4. which source_file pairs collide'
select files::text as source_files, count(*) as groups, sum(n - 1) as extra_rows
  from pg_temp.k1_dupe group by 1 order by 3 desc limit 15;

\echo '== 5. are identical-price groups truly redundant (same loaded_at too)?'
select (first_loaded = last_loaded) as same_loaded_at,
       count(*) as groups
  from pg_temp.k1_dupe where nd = 1 group by 1 order by 1;

\echo '== 6. top 15 markets / commodities hit by duplicate groups'
select state_name, market_name, count(*) as groups, sum(n - 1) as extra_rows
  from pg_temp.k1_dupe group by 1,2 order by 4 desc limit 15;

select commodity_name, count(*) as groups, sum(n - 1) as extra_rows
  from pg_temp.k1_dupe group by 1 order by 3 desc limit 15;

\echo '== 7. the groups whose prices DIFFER (R2: never delete, list for review)'
select p.id, p.state_name, p.district_name, p.market_name, p.commodity_name,
       p.variety, p.grade, p.arrival_date,
       p.min_price, p.max_price, p.modal_price, p.arrivals_tonnes,
       p.source_file, p.loaded_at
  from market_intel.mandi_prices p
  join pg_temp.k1_dupe d using (state_name, district_name, market_name,
                                commodity_name, variety, grade, arrival_date)
 where d.nd > 1
 order by p.state_name, p.market_name, p.commodity_name, p.arrival_date, p.id;
