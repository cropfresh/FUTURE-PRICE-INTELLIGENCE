-- 031 down — restore the 025 definition of the continuity SLI.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/031_continuity_indicator.down.sql
\set ON_ERROR_STOP on

BEGIN;

DROP MATERIALIZED VIEW IF EXISTS market_intel.continuity_sli_top200;
DROP VIEW IF EXISTS market_intel.v_series_continuity_sli;

CREATE VIEW market_intel.v_series_continuity_sli AS
WITH horizon AS (
    SELECT date_trunc('month', max(arrival_date))::date AS last_month
      FROM market_intel.mandi_prices
), window_ AS (
    SELECT (last_month - interval '25 months')::date AS first_month,
           last_month
      FROM horizon
), monthly AS (
    SELECT p.commodity_name, p.market_name,
           count(*) AS rows_in_window,
           count(DISTINCT date_trunc('month', p.arrival_date)) AS months_present
      FROM market_intel.mandi_prices p, window_ w
     WHERE p.arrival_date >= w.first_month
     GROUP BY 1, 2
), ranked AS (
    SELECT m.*, row_number() OVER (ORDER BY rows_in_window DESC) AS rank
      FROM monthly m
)
SELECT rank, commodity_name, market_name, rows_in_window, months_present,
       26 AS months_in_window,
       months_present >= 24 AS meets_continuity_slo,
       round(100.0 * months_present / 26, 1) AS coverage_pct
  FROM ranked
 WHERE rank <= 200;

COMMENT ON VIEW market_intel.v_series_continuity_sli IS
    'Continuity SLI: the 200 busiest commodity/mandi series and how many of the last 26 months they cover. SLO: >= 24 months.';

COMMIT;
