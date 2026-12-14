-- K1 / R5 — grade shares around the Nov 2025 boundary. Read-only.
\set ON_ERROR_STOP on
\timing on
set work_mem = '256MB';

with g as materialized (
  select case when arrival_date < date '2025-11-01' then 'pre' else 'post' end as era,
         coalesce(nullif(btrim(grade),''),'(blank)') as grade,
         commodity_name,
         arrival_date,
         modal_price
    from market_intel.mandi_prices
   where arrival_date between date '2025-05-01' and date '2026-06-30'
),
monthly as (
  select date_trunc('month', arrival_date)::date as mo, grade, count(*) as n
    from g group by 1,2
),
tot as (select mo, sum(monthly.n) as n_all from monthly group by 1)
select 'M ' || monthly.mo || ' ' || rpad(monthly.grade, 14) ||
       lpad(round((100.0*monthly.n/t.n_all)::numeric, 2)::text, 7) || '%  n=' || monthly.n as line
  from monthly join tot t using (mo)
 where grade in ('FAQ','Local','Other','Non-FAQ')
 order by mo, grade;

\echo '== 1. all grade values, whole table'
select coalesce(nullif(btrim(grade),''),'(blank)') as grade, count(*) as rows,
       round(100.0*count(*)/sum(count(*)) over (), 3) as pct
  from market_intel.mandi_prices group by 1 order by 2 desc;

\echo '== 2. FAQ vs Local share, pre (<2025-11) vs post (>=2025-11), top 20 commodities'
with g as (
  select commodity_name,
         case when arrival_date < date '2025-11-01' then 'pre' else 'post' end as era,
         coalesce(nullif(btrim(grade),''),'(blank)') as grade,
         count(*) as n,
         percentile_cont(0.5) within group (order by modal_price) filter (where modal_price > 0) as med
    from market_intel.mandi_prices
   where arrival_date >= date '2025-01-01'
   group by 1,2,3
)
select commodity_name,
       sum(n) filter (where era='pre'  and grade='FAQ')        as faq_pre,
       sum(n) filter (where era='pre'  and grade='Local')      as local_pre,
       sum(n) filter (where era='post' and grade='FAQ')        as faq_post,
       sum(n) filter (where era='post' and grade='Local')      as local_post,
       round((max(med) filter (where era='pre'  and grade='FAQ'))::numeric, 0)   as med_faq_pre,
       round((max(med) filter (where era='post' and grade='Local'))::numeric, 0) as med_local_post,
       sum(n) as rows_all
  from g
 group by 1
having sum(n) filter (where grade='FAQ') > 0
 order by rows_all desc limit 20;
