-- Gap report: every calendar date with zero mandi-price rows.
-- Usage: psql "$DATABASE_URL" -f scripts/sql/gap_report.sql
-- Summary by year first, then the full list of missing dates.
WITH days AS (
    SELECT generate_series('2020-01-01'::date, current_date, '1 day')::date AS d
),
counts AS (
    SELECT arrival_date AS d, count(*) AS n
    FROM market_intel.mandi_prices
    GROUP BY arrival_date
),
missing AS (
    SELECT days.d FROM days
    LEFT JOIN counts USING (d)
    WHERE counts.n IS NULL OR counts.n = 0
)
SELECT date_part('year', d)::int AS year, count(*) AS missing_days,
       min(d) AS first_missing, max(d) AS last_missing
FROM missing GROUP BY 1 ORDER BY 1;

SELECT d AS missing_date FROM missing ORDER BY d;
