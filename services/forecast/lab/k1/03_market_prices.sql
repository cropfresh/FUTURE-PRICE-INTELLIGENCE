-- K1 / R3 — price-continuity evidence for market merges.
-- Single read-only statement: no temp tables, no DDL, no DML.
-- For each candidate pair: top-5 commodities (by rows), median modal_price over
-- the last 30 reporting days of the older spelling vs the first 30 reporting
-- days of the newer one.  R3 tolerance: ratio within 0.75 .. 1.25 (+/-25%).
\set ON_ERROR_STOP on
\timing on
set work_mem = '256MB';
set max_parallel_workers_per_gather = 4;

with
mkt as materialized (
  select p.state_name, p.market_name,
         count(*) as rows, min(p.arrival_date) as first_seen,
         max(p.arrival_date) as last_seen,
         btrim(regexp_replace(regexp_replace(lower(p.market_name),
               '[^a-z0-9]+', ' ', 'g'), ' +', ' ', 'g')) as norm
    from market_intel.mandi_prices p
   group by 1,2
),
m as materialized (
  select mkt.*, sm.state_id,
         regexp_replace(mkt.norm, ' apmc$', '') as base_norm,
         (mkt.norm ~ ' apmc$') as has_apmc_suffix
    from mkt join public.state_master sm on sm.state_name = mkt.state_name
),
mc as materialized (
  select m.state_id, m.market_name, p.commodity_name, count(*) as n
    from market_intel.mandi_prices p
    join m on m.state_name = p.state_name and m.market_name = p.market_name
   group by 1,2,3
),
days as materialized (
  select state_name, market_name, arrival_date, 'first' as win,
         row_number() over (partition by state_name, market_name order by arrival_date) as rn
    from (select distinct state_name, market_name, arrival_date
            from market_intel.mandi_prices) d
  union all
  select state_name, market_name, arrival_date, 'last',
         row_number() over (partition by state_name, market_name order by arrival_date desc)
    from (select distinct state_name, market_name, arrival_date
            from market_intel.mandi_prices) d
),
edge as materialized (
  select d.state_name, d.market_name, d.win, p.commodity_name,
         count(*) as n,
         percentile_cont(0.5) within group (order by p.modal_price) as med
    from days d
    join market_intel.mandi_prices p
      on p.state_name = d.state_name and p.market_name = d.market_name
     and p.arrival_date = d.arrival_date
   where d.rn <= 30 and p.modal_price > 0
   group by 1,2,3,4
),
pair as materialized (
  select row_number() over (order by a.state_id, a.base_norm, a.market_name, b.market_name) as pair_id,
         a.state_id, a.base_norm,
         case when a.first_seen <= b.first_seen then a.market_name else b.market_name end as old_name,
         case when a.first_seen <= b.first_seen then b.market_name else a.market_name end as new_name,
         case when a.first_seen <= b.first_seen then a.rows else b.rows end as old_rows,
         case when a.first_seen <= b.first_seen then b.rows else a.rows end as new_rows,
         case when a.first_seen <= b.first_seen then a.first_seen else b.first_seen end as old_first,
         case when a.first_seen <= b.first_seen then a.last_seen  else b.last_seen  end as old_last,
         case when a.first_seen <= b.first_seen then b.first_seen else a.first_seen end as new_first,
         case when a.first_seen <= b.first_seen then b.last_seen  else a.last_seen  end as new_last,
         coalesce(round(100.0 * greatest(0, least(a.last_seen,b.last_seen) - greatest(a.first_seen,b.first_seen) + 1)
               / nullif(least(a.last_seen - a.first_seen, b.last_seen - b.first_seen) + 1, 0), 2), 0) as overlap_pct
    from m a join m b
      on b.state_id = a.state_id and b.base_norm = a.base_norm
     and b.market_name > a.market_name
),
top as materialized (
  select pair_id, commodity_name from (
    select pair_id, commodity_name,
           row_number() over (partition by pair_id order by n desc) as rnk
      from (select t.pair_id, t.commodity_name, sum(t.n) as n
              from (select p.pair_id, mc.commodity_name, mc.n
                      from pair p join mc on mc.state_id = p.state_id and mc.market_name = p.old_name
                     union all
                    select p.pair_id, mc.commodity_name, mc.n
                      from pair p join mc on mc.state_id = p.state_id and mc.market_name = p.new_name) t
             group by 1,2) u) v
   where rnk <= 5
),
verdict as materialized (
  select p.pair_id, p.state_id, p.base_norm, p.old_name, p.new_name,
         p.old_rows, p.new_rows, p.old_first, p.old_last, p.new_first, p.new_last,
         p.overlap_pct,
         count(1) filter (where r.med_old is not null) as n_cmp,
         max(abs(r.pct_dev)) filter (where r.med_old is not null) as worst_pct_dev,
         count(1) filter (where r.med_old is not null and abs(r.pct_dev) <= 25) as n_within25,
         round((percentile_cont(0.5) within group (order by r.ratio)
                filter (where r.med_old is not null))::numeric, 3) as median_ratio
    from pair p
    left join (
      select t.pair_id, t.commodity_name,
             eo.med as med_old, en.med as med_new,
             (en.med / nullif(eo.med,0)) as ratio,
             (100*(en.med/nullif(eo.med,0) - 1)) as pct_dev
        from top t
        join pair pp on pp.pair_id = t.pair_id
        join m mo on mo.state_id = pp.state_id and mo.market_name = pp.old_name
        join m mn on mn.state_id = pp.state_id and mn.market_name = pp.new_name
        left join edge eo on eo.state_name = mo.state_name and eo.market_name = mo.market_name
                         and eo.win = 'last'  and eo.commodity_name = t.commodity_name
        left join edge en on en.state_name = mn.state_name and en.market_name = mn.market_name
                         and en.win = 'first' and en.commodity_name = t.commodity_name
    ) r on r.pair_id = p.pair_id
   group by 1,2,3,4,5,6,7,8,9,10,11,12
)
select sec, line from (
  -- 1. evidence windows
  select 1 as sec, format('%-6s %10s %12s', win, windows, rows) as line, 1 as o
    from (select win, count(*) as windows, sum(n) as rows from edge group by 1) z
  -- 2a. strict verdict (R3 as written: max deviation over top-5 <= 25%)
  union all
  select 2, format('%-42s %8s %14s', verdict, pairs, rows), 1
    from (select case when overlap_pct > 5 and worst_pct_dev is null then 'queue: concurrent, no price evidence'
                      when overlap_pct > 5 and worst_pct_dev <= 25  then 'queue: concurrent spellings (overlap>5%)'
                      when overlap_pct > 5                          then 'queue: concurrent + price break'
                      when n_cmp = 0                                then 'queue: no comparable commodities'
                      when worst_pct_dev <= 25                      then 'merge: all criteria pass'
                      else 'queue: price break >25%' end as verdict,
                 count(*) as pairs, sum(old_rows + new_rows) as rows
            from verdict group by 1) z
  -- 2b. relaxed verdict (median ratio within 0.75..1.25 and >=3 of top-5 within +/-25%)
  union all
  select 3, format('%-42s %8s %14s', verdict, pairs, rows), 1
    from (select case when overlap_pct > 5 then 'queue: concurrent spellings (overlap>5%)'
                      when n_cmp = 0      then 'queue: no comparable commodities'
                      when n_cmp < 3      then 'queue: only 1-2 comparable commodities'
                      when median_ratio between 0.75 and 1.25 and n_within25 >= 3
                                          then 'merge: median within 25%, >=3 of 5 within 25%'
                      else 'queue: price break' end as verdict,
                 count(*) as pairs, sum(old_rows + new_rows) as rows
            from verdict group by 1) z
  -- 3. price-continuity bands for sequential (overlap<=5%) pairs
  union all
  select 4, format('%-22s %8s', band, pairs), 1
    from (select case when n_cmp = 0 then 'no evidence (queued)'
                      when worst_pct_dev <= 5  then 'a) within 5%'
                      when worst_pct_dev <= 15 then 'b) 5-15%'
                      when worst_pct_dev <= 25 then 'c) 15-25%'
                      when worst_pct_dev <= 50 then 'd) 25-50%'
                      else 'e) >50%' end as band, count(*) as pairs
            from verdict where overlap_pct <= 5 group by 1) z
  -- 4. top 20 accepted merges by rows (strict)
  union all
  select 5, format('%-3s %-36s %-36s %8s %8s %-10s %-10s %6s %3s %7s %6s',
                   state_id, left(old_name,36), left(new_name,36), old_rows, new_rows,
                   old_last, new_first, overlap_pct, n_cmp,
                   round(worst_pct_dev::numeric,1), median_ratio), 1
    from (select *, row_number() over (order by old_rows + new_rows desc) as rn
            from verdict where overlap_pct <= 5 and n_cmp > 0 and worst_pct_dev <= 25) z
   where rn <= 20
  -- 5. top 20 that strict queues but the relaxed rule would merge
  union all
  select 6, format('%-3s %-36s %-36s %8s %8s %-10s %-10s %6s %3s %7s %6s',
                   state_id, left(old_name,36), left(new_name,36), old_rows, new_rows,
                   old_last, new_first, overlap_pct, n_cmp,
                   round(worst_pct_dev::numeric,1), median_ratio), 1
    from (select *, row_number() over (order by old_rows + new_rows desc) as rn
            from verdict
           where overlap_pct <= 5 and n_cmp >= 3
             and median_ratio between 0.75 and 1.25 and n_within25 >= 3
             and not (worst_pct_dev <= 25)) z
   where rn <= 20
  -- 6. identity counts under each rule
  union all
  select 7, format('identity_groups=%s raw_state_names=%s pairs=%s strict_accepted=%s relaxed_accepted=%s strict_collapse=%s relaxed_collapse=%s',
                   ig, rn2, tp, pa, pb, ca, cb), 1
    from (select (select count(distinct (state_id, base_norm)) from m) as ig,
                 (select count(*) from m) as rn2,
                 (select count(*) from verdict) as tp,
                 (select count(*) from verdict where overlap_pct <= 5 and n_cmp > 0 and worst_pct_dev <= 25) as pa,
                 (select count(*) from verdict where overlap_pct <= 5 and n_cmp >= 3
                        and median_ratio between 0.75 and 1.25 and n_within25 >= 3) as pb,
                 (select coalesce(sum(n_names-1),0) from (select state_id, base_norm, count(1)+1 as n_names,
                        count(1) filter (where overlap_pct <= 5 and n_cmp > 0 and worst_pct_dev <= 25) as n_ok
                        from verdict group by 1,2) a where n_ok = n_names - 1) as ca,
                 (select coalesce(sum(n_names-1),0) from (select state_id, base_norm, count(1)+1 as n_names,
                        count(1) filter (where overlap_pct <= 5 and n_cmp >= 3
                              and median_ratio between 0.75 and 1.25 and n_within25 >= 3) as n_ok
                        from verdict group by 1,2) a where n_ok = n_names - 1) as cb) z
  -- 7. the 11 J2 markets, both verdicts
  union all
  select 8, format('%-3s %-34s %-34s %8s %8s %-10s %-10s %6s %3s %7s %6s %s', state_id,
                   left(old_name,34), left(new_name,34), old_rows, new_rows,
                   old_last, new_first, overlap_pct, n_cmp,
                   round(worst_pct_dev::numeric,1), median_ratio,
                   case when overlap_pct <= 5 and n_cmp > 0 and worst_pct_dev <= 25 then 'STRICT+MERGE'
                        when overlap_pct <= 5 and n_cmp >= 3 and median_ratio between 0.75 and 1.25 and n_within25 >= 3 then 'relaxed-only'
                        else 'queue' end), 2
    from verdict
   where base_norm in ('azadpur','palakkad','lucknow','pune','mumbai','saharanpur',
                       'gorakhpur','manjeri','aligarh','pratapgarh','jalandhar city jalandhar')
) out
order by sec, o, line;
