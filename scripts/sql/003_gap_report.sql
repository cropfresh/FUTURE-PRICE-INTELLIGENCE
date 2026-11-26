-- Gap report: dates between 2020-01-01 and today with 0 rows in
-- market_intel.mandi_prices, grouped by year.
--   psql "postgres://cropfresh@127.0.0.1:5433/market_intel" \
--     -f scripts/sql/003_gap_report.sql
WITH days AS (
    SELECT d::date AS day
    FROM generate_series('2020-01-01'::date, CURRENT_DATE, INTERVAL '1 day') d
),
present AS (
    SELECT DISTINCT arrival_date FROM market_intel.mandi_prices
),
missing AS (
    SELECT day FROM days
    EXCEPT
    SELECT arrival_date FROM present
)
SELECT to_char(day, 'YYYY')                          AS year,
       count(*)                                      AS missing_days,
       min(day)::text                                AS first_missing,
       max(day)::text                                AS last_missing
FROM missing
GROUP BY 1
ORDER BY 1;
