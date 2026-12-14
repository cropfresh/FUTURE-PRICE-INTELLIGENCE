-- K1 / R3+R4 — market identity inventory (read-only; temp tables only).
-- Identity key: state_id + name normalised as lower -> non-alphanumeric to space
-- -> collapse spaces -> strip one trailing 'APMC'.  Trailing APMC is retained
-- as a flag; the raw name is never modified.
\set ON_ERROR_STOP on
\timing on
set work_mem = '256MB';
set max_parallel_workers_per_gather = 4;

\echo '== 0a. state coverage'
select count(distinct p.state_name) as price_states,
       count(distinct sm.state_id)   as master_states,
       count(*) filter (where sm.state_id is null) as rows_state_not_in_master
  from market_intel.mandi_prices p
  left join public.state_master sm on sm.state_name = p.state_name;

drop table if exists pg_temp.k1_mkt;
create temp table k1_mkt as
with n as (
  select p.state_name,
         p.market_name,
         count(*)                     as rows,
         min(p.arrival_date)          as first_seen,
         max(p.arrival_date)          as last_seen,
         count(distinct p.arrival_date) as days,
         array_agg(distinct p.district_name) as districts,
         btrim(regexp_replace(regexp_replace(lower(p.market_name),
               '[^a-z0-9]+', ' ', 'g'), ' +', ' ', 'g')) as norm
    from market_intel.mandi_prices p
   group by 1,2
)
select n.*,
       coalesce(sm.state_id, -1)                                   as state_id,
       regexp_replace(n.norm, ' apmc$', '')                        as base_norm,
       (n.norm ~ ' apmc$')                                         as has_apmc_suffix
  from n
  left join public.state_master sm on sm.state_name = n.state_name;

analyze pg_temp.k1_mkt;

\echo '== 0b. name inventory'
select count(*) as raw_names,
       count(*) filter (where has_apmc_suffix) as with_apmc,
       count(distinct (state_id, base_norm))   as identity_groups,
       count(distinct base_norm)               as base_names_all_states,
       sum(rows)                               as total_rows
  from pg_temp.k1_mkt;

\echo '== 0c. group size distribution (by state_id + base_norm)'
select n_names, count(*) as groups, sum(rows) as rows
  from (select state_id, base_norm, count(*) as n_names, sum(rows) as rows
          from pg_temp.k1_mkt group by 1,2) g
 group by 1 order by 1;

\echo '== 0d. how many base names collide across states (must never merge)'
select count(*) as base_names_in_multiple_states
  from (select base_norm from pg_temp.k1_mkt
         group by 1 having count(distinct state_id) > 1) s;

\echo '== 0e. multi-name groups: district spread'
select case when n_districts = 1 then 'single district' else 'spans districts' end as kind,
       count(*) as groups
  from (select state_id, base_norm, count(distinct d) as n_districts
          from (select distinct state_id, base_norm, unnest(districts) as d
                  from pg_temp.k1_mkt) x
         group by 1,2 having count(*) > 0) y
 group by 1;

\echo '== 1. pairwise candidate merges (same state, same base name, different raw name)'
drop table if exists pg_temp.k1_pairs;
create temp table k1_pairs as
select a.state_id,
       a.base_norm,
       a.market_name as name_a, b.market_name as name_b,
       a.rows as rows_a, b.rows as rows_b,
       a.days as days_a, b.days as days_b,
       a.first_seen as first_a, a.last_seen as last_a,
       b.first_seen as first_b, b.last_seen as last_b,
       a.has_apmc_suffix as apmc_a, b.has_apmc_suffix as apmc_b,
       greatest(0, least(a.last_seen, b.last_seen)
                   - greatest(a.first_seen, b.first_seen) + 1) as overlap_days,
       least(a.last_seen - a.first_seen, b.last_seen - b.first_seen) + 1 as shorter_span_days
  from pg_temp.k1_mkt a
  join pg_temp.k1_mkt b
    on b.state_id = a.state_id and b.base_norm = a.base_norm
   and b.market_name > a.market_name;

alter table pg_temp.k1_pairs add column overlap_pct numeric;
update pg_temp.k1_pairs
   set overlap_pct = round(100.0 * overlap_days / nullif(shorter_span_days, 0), 2);

\echo '== 2. pairs: overlap distribution'
select case when overlap_pct = 0            then 'a) 0% (clean rename)'
            when overlap_pct <= 5           then 'b) 0-5%'
            when overlap_pct <= 50          then 'c) 5-50%'
            else                                 'd) >50%'
       end as overlap_band,
       count(*) as pairs, sum(rows_a + rows_b) as rows
  from pg_temp.k1_pairs group by 1 order by 1;

\echo '== 3. pairs: which side carries the APMC suffix'
select case when apmc_a and apmc_b then 'both have APMC'
            when apmc_a then 'only A (lexically later) has APMC'
            when apmc_b then 'only B has APMC'
            else 'neither has APMC'
       end as suffix_pattern,
       count(*) as pairs
  from pg_temp.k1_pairs group by 1 order by 2 desc;

\echo '== 4. pairs: does the later name start after the earlier one ends?'
select case when first_seen_later > last_seen_earlier + 1 then 'gap between series'
            when first_seen_later between last_seen_earlier - 30 and last_seen_earlier then 'starts within 30d of end'
            else 'starts well before earlier series ends'
       end as pattern, count(*) as pairs
  from (select case when first_a >= first_b then first_a else first_b end as first_seen_later,
               case when first_a >= first_b then last_b  else last_a  end as last_seen_earlier
          from pg_temp.k1_pairs) z
 group by 1 order by 2 desc;

\echo '== 5. top 12 multi-name groups by rows'
select state_id, base_norm, count(*) as names, sum(rows_a) as rows,
       string_agg(distinct name_a, ' | ') as spellings
  from (select state_id, base_norm, name_a, rows_a from pg_temp.k1_pairs) x
 group by 1,2 order by 4 desc limit 12;

\echo '== R4. names with no plain base, first seen after 2025-11-01'
select m.state_name, m.districts as district, m.market_name as raw_name,
       m.first_seen, m.last_seen, m.rows, m.days
  from pg_temp.k1_mkt m
 where m.has_apmc_suffix
   and not exists (select 1 from pg_temp.k1_mkt p
                    where p.state_id = m.state_id and p.base_norm = m.base_norm
                      and not p.has_apmc_suffix)
   and m.first_seen >= date '2025-11-01'
 order by m.rows desc;
