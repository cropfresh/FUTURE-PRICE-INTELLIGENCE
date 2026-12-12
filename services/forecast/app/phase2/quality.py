"""commodity x mandi data-quality mart (Phase 2).

market_intel.commodity_mandi_data_quality is one row per
(state, district, market, commodity) with the row count, the active date span,
the missing-arrivals rate and the share of rows flagged as a price spike. The
mart is derived from market_intel.mandi_prices and market_intel.price_quarantine
by market_intel.refresh_commodity_mandi_data_quality() (migration 018), so it is
safe to rebuild at any time and never touches a price row.
"""

REFRESH_SQL = "SELECT market_intel.refresh_commodity_mandi_data_quality(%s)"

SUMMARY_SQL = """
SELECT count(*) AS series,
       coalesce(sum(row_count), 0) AS rows,
       count(*) FILTER (WHERE missing_arrivals_rows > 0) AS series_missing_arrivals,
       count(*) FILTER (WHERE outlier_rows > 0) AS series_with_outliers,
       max(last_date) AS latest_date
  FROM market_intel.commodity_mandi_data_quality
"""


def refresh(conn, run_id: str) -> int:
    """Rebuild the mart; returns the number of series rows written."""
    with conn.cursor() as cur:
        cur.execute(REFRESH_SQL, (run_id,))
        return cur.fetchone()[0]


def summary(conn):
    with conn.cursor() as cur:
        cur.execute(SUMMARY_SQL)
        return cur.fetchone()


def stalest(conn, limit: int = 10):
    """Series whose last observation is furthest behind the newest one."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT state_name, district_name, market_name, commodity_name,
                      last_date, row_count, missing_arrivals_pct
                 FROM market_intel.commodity_mandi_data_quality
                WHERE last_date < (SELECT max(last_date)
                                     FROM market_intel.commodity_mandi_data_quality)
                ORDER BY last_date, row_count DESC
                LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()
