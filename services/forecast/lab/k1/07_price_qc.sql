-- K1 / R8 — price QC. Report only: nothing stored, no DDL, no DML.
-- Series = (state_name, market_name, commodity_name, variety, grade).
-- Run: psql "$DATABASE_URL" -f services/forecast/lab/k1/07_price_qc.sql
\set ON_ERROR_STOP on
\timing on
set work_mem = '128MB';
set max_parallel_workers_per_gather = 2;

with
tot as materialized (select count(*) as n from market_intel.mandi_prices),
sm as materialized (
  select state_name, market_name, commodity_name, variety, grade,
         count(*) as n,
         percentile_cont(0.5) within group (order by modal_price)
           filter (where modal_price > 0) as med
    from market_intel.mandi_prices
   group by 1,2,3,4,5
),
cs as materialized (
  select state_name, commodity_name,
         percentile_cont(0.5) within group (order by modal_price)
           filter (where modal_price > 0) as med,
         count(*) as n
    from market_intel.mandi_prices
   group by 1,2
),
rep as materialized (
  select state_name, market_name, commodity_name, variety, grade, modal_price,
         count(distinct arrival_date) as days_rep,
         min(arrival_date) as first_d, max(arrival_date) as last_d
    from market_intel.mandi_prices
   group by 1,2,3,4,5,6
  having count(distinct arrival_date) >= 30
),
outl as materialized (
  select p.state_name, p.market_name, p.commodity_name, p.variety, p.grade,
         p.arrival_date, p.modal_price, s.med,
         case when p.modal_price > 10*s.med then 'a) modal > 10x series median'
              else 'b) modal < 0.1x series median' end as cat,
         round((p.modal_price / nullif(s.med,0))::numeric, 2) as ratio
    from market_intel.mandi_prices p
    join sm s on s.state_name = p.state_name and s.market_name = p.market_name
             and s.commodity_name = p.commodity_name
             and s.variety is not distinct from p.variety
             and s.grade is not distinct from p.grade
   where s.med > 0 and p.modal_price > 0
     and (p.modal_price > 10*s.med or p.modal_price < 0.1*s.med)
),
unit as materialized (
  select s.state_name, s.market_name, s.commodity_name, s.variety, s.n,
         s.med as smed, c.med as cmed, (s.med/nullif(c.med,0)) as ratio
    from sm s join cs c using (state_name, commodity_name)
   where c.med > 0 and s.med > 0 and (s.med >= 20*c.med or s.med <= c.med/20)
)
select sec, line from (
  -- 1. structural QC counts
  select 1 as sec, format('%-46s %12s %8s', metric, n, pct) as line, 1 as o
    from (select 'rows in market_intel.mandi_prices' as metric, t.n, 100.0 as pct from tot t
          union all select 'modal < min_price', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where modal_price < min_price
          union all select 'modal > max_price', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where modal_price > max_price
          union all select 'min_price > max_price', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where min_price > max_price
          union all select 'any price <= 0', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where min_price <= 0 or max_price <= 0 or modal_price <= 0
          union all select 'any price is NULL', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where min_price is null or max_price is null or modal_price is null
          union all select 'arrivals NULL or 0', count(*), round((100.0*count(*)/(select n from tot))::numeric,3)
            from market_intel.mandi_prices where arrivals_tonnes is null or arrivals_tonnes = 0
          union all select 'distinct series', count(*), 100.0 from sm) z
  -- 2. examples: modal outside [min,max]
  union all
  select 2, format('%-16s %-28s %-24s %-12s %-10s %8s %8s %8s', state_name, left(market_name,28),
                   left(commodity_name,24), left(coalesce(variety,'-'),12), arrival_date,
                   min_price, max_price, modal_price), 1
    from (select * from market_intel.mandi_prices
           where modal_price < min_price or modal_price > max_price
           order by arrival_date desc limit 10) z
  -- 3. examples: non-positive prices
  union all
  select 3, format('%-16s %-28s %-24s %-12s %-10s %8s %8s %8s', state_name, left(market_name,28),
                   left(commodity_name,24), left(coalesce(variety,'-'),12), arrival_date,
                   min_price, max_price, modal_price), 1
    from (select * from market_intel.mandi_prices
           where min_price <= 0 or max_price <= 0 or modal_price <= 0
           order by arrival_date desc limit 10) z
  -- 4. counts for 10x / 0.1x series-median outliers
  union all
  select 4, format('%-38s %10s %10s', cat, rows, series), 1
    from (select cat, count(*) as rows,
                 count(distinct (state_name,market_name,commodity_name,variety,grade)) as series
            from outl group by 1) z
  -- 5. examples of the 10x / 0.1x outliers
  union all
  select 5, format('%-32s %-16s %-26s %-22s %-10s %8s %8s %6s', cat, state_name, left(market_name,26),
                   left(commodity_name,22), arrival_date, modal_price,
                   round(med::numeric,0), ratio), 1
    from (select *, row_number() over (partition by cat order by ratio desc) as rn from outl) z
   where rn <= 10
  -- 6. series with >=30 reporting days at one identical modal price
  union all
  select 6, format('%-46s %10s %10s', 'series+price pairs repeated on >=30 days',
                   pairs, series), 1
    from (select count(*) as pairs,
                 count(distinct (state_name,market_name,commodity_name,variety,grade)) as series
            from rep) z
  union all
  select 7, format('%-16s %-28s %-24s %-12s %8s %6s %-10s %-10s', state_name, left(market_name,28),
                   left(commodity_name,24), left(coalesce(variety,'-'),12), modal_price,
                   days_rep, first_d, last_d), 1
    from (select * from rep order by days_rep desc, modal_price limit 10) z
  -- 8. unit errors: series median >=20x or <=1/20 of the commodity-state median
  union all
  select 8, format('%-46s %10s %10s %8s', 'series at >=20x or <=1/20 commodity-state median',
                   series, rows, pct), 1
    from (select count(*) as series, sum(n) as rows,
                 round((100.0*count(*)/(select count(*) from sm))::numeric, 2) as pct
            from unit) z
  union all
  select 9, format('%-16s %-26s %-26s %-12s %10s %10s %8s', state_name, left(commodity_name,26),
                   left(market_name,26), left(coalesce(variety,'-'),12),
                   round(smed::numeric,0), round(cmed::numeric,0),
                   round(ratio::numeric,2)), 1
    from (select * from unit order by ratio desc limit 10) z
) out
order by sec, o, line;
