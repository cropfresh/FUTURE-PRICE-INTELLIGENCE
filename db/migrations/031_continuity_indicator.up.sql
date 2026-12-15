-- 031 — Story 1.3: one continuity indicator for the top-200 series.
--
-- 025 defined market_intel.v_series_continuity_sli on a 2-part
-- (commodity, mandi) key from before 029 resolved market identity: one series
-- counted twice under two spellings could hold two ranks. 029/030 made the
-- resolved 4-part identity the series key, so the SLI is rebuilt on it here,
-- and a materialized view backs the reads: GET /admin/health is polled every
-- 15 minutes, while the raw view scans the whole price store.
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/031_continuity_indicator.up.sql
\set ON_ERROR_STOP on

BEGIN;

-- ---------------------------------------------------------------------------
-- 1. The single definition of the SLI (REQ-09, OKR-3)
-- ---------------------------------------------------------------------------
-- Top-200 by rows in the trailing 26-month window. The bar stays "24 of the
-- last 26 months"; months_spanned exposes how long the series has actually
-- reported (its own first and last observed day), so a young series that
-- cannot reach 24 is told apart from one with holes instead of being hidden.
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
    SELECT p.state_name, p.district_name, p.market_name, p.commodity_name,
           count(*) AS rows_in_window,
           count(DISTINCT date_trunc('month', p.arrival_date)) AS months_present,
           min(p.arrival_date) AS first_seen,
           max(p.arrival_date) AS last_seen
      FROM market_intel.mandi_prices p, window_ w
     WHERE p.arrival_date >= w.first_month
     GROUP BY 1, 2, 3, 4
), ranked AS (
    SELECT m.*, row_number() OVER (ORDER BY rows_in_window DESC,
                                   commodity_name, market_name) AS rank
      FROM monthly m
)
SELECT rank, state_name, district_name, market_name, commodity_name,
       rows_in_window, months_present,
       ((extract(year  FROM date_trunc('month', last_seen))
         - extract(year  FROM date_trunc('month', first_seen))) * 12
        + extract(month FROM date_trunc('month', last_seen))
        - extract(month FROM date_trunc('month', first_seen)) + 1)::int
         AS months_spanned,
       26 AS months_in_window,
       24 AS months_required,
       months_present >= 24 AS meets_continuity_slo,
       round(100.0 * months_present / 26, 1) AS coverage_pct
  FROM ranked
 WHERE rank <= 200;

COMMENT ON VIEW market_intel.v_series_continuity_sli IS
    'Continuity SLI (REQ-09, OKR-3): the 200 busiest series on the resolved 4-part identity and how many of the last 26 months they cover. SLO: >= 24 months.';

-- ---------------------------------------------------------------------------
-- 2. The read surface the daily job refreshes and the health read polls
-- ---------------------------------------------------------------------------
CREATE MATERIALIZED VIEW market_intel.continuity_sli_top200 AS
SELECT * FROM market_intel.v_series_continuity_sli;

CREATE UNIQUE INDEX IF NOT EXISTS ux_continuity_sli_top200_series
    ON market_intel.continuity_sli_top200
    (state_name, district_name, market_name, commodity_name);

COMMENT ON MATERIALIZED VIEW market_intel.continuity_sli_top200 IS
    'Refreshed by the daily job (services/forecast/scripts/daily_job.py); read by GET /admin/health and lab/coverage_audit.py.';

COMMIT;
