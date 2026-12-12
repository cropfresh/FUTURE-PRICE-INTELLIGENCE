"""Price and arrival hygiene for the canonical store (Phase 2).

Rows are never deleted or rewritten: a row that fails a rule is copied into
market_intel.price_quarantine with the reason and the values at the time of the
check, and market_intel.v_mandi_prices_clean is what features read.

Rules
-----
non_positive_price   modal_price <= 0
min_gt_max           min_price > max_price
modal_outside_range  modal_price outside [min_price, max_price]
price_spike          |modal_price - series median| > 6 * 1.4826 * MAD

The spike rule uses the whole-history median and MAD of the (commodity, state,
market) series. A trailing window would be more local, but a full-history
robust centre is cheap enough to rebuild daily at 28M rows and does not drift
with the gaps that this phase is measuring.
"""
from collections import Counter

SPIKE_Z = 6.0
MAD_TO_SIGMA = 1.4826

COLUMNS = (
    "row_id, arrival_date, state_name, district_name, market_name, "
    "commodity_name, variety, grade, min_price, max_price, modal_price"
)

RULE_PREDICATES = {
    "non_positive_price": "p.modal_price IS NOT NULL AND p.modal_price <= 0",
    "min_gt_max": (
        "p.min_price IS NOT NULL AND p.max_price IS NOT NULL "
        "AND p.min_price > p.max_price"
    ),
    "modal_outside_range": (
        "p.min_price IS NOT NULL AND p.max_price IS NOT NULL "
        "AND (p.modal_price < p.min_price OR p.modal_price > p.max_price)"
    ),
}

RULE_SQL = """
INSERT INTO market_intel.price_quarantine
       ({columns}, reason, detail, run_id)
SELECT p.id, p.arrival_date, p.state_name, p.district_name, p.market_name,
       p.commodity_name, p.variety, p.grade, p.min_price, p.max_price,
       p.modal_price, %s, '{{}}'::jsonb, %s
  FROM market_intel.mandi_prices p
 WHERE {predicate}
ON CONFLICT (row_id, reason) DO NOTHING
"""

STATS_SQL = """
CREATE TEMP TABLE tmp_series_median ON COMMIT DROP AS
SELECT commodity_name, state_name, market_name,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS median
  FROM market_intel.mandi_prices
 WHERE modal_price > 0
 GROUP BY 1, 2, 3
"""

MAD_SQL = """
CREATE TEMP TABLE tmp_series_mad ON COMMIT DROP AS
SELECT s.commodity_name, s.state_name, s.market_name, s.median,
       percentile_cont(0.5) WITHIN GROUP (
           ORDER BY abs(p.modal_price - s.median)) AS mad
  FROM market_intel.mandi_prices p
  JOIN tmp_series_median s
    ON s.commodity_name = p.commodity_name
   AND s.state_name = p.state_name
   AND s.market_name = p.market_name
 WHERE p.modal_price > 0
 GROUP BY 1, 2, 3, 4
"""

SPIKE_SQL = f"""
INSERT INTO market_intel.price_quarantine
       ({COLUMNS}, reason, detail, run_id)
SELECT p.id, p.arrival_date, p.state_name, p.district_name, p.market_name,
       p.commodity_name, p.variety, p.grade, p.min_price, p.max_price,
       p.modal_price, 'price_spike',
       jsonb_build_object(
           'median', m.median,
           'mad', m.mad,
           'z', round((abs(p.modal_price - m.median) /
                       ({MAD_TO_SIGMA} * m.mad))::numeric, 2)),
       %s
  FROM market_intel.mandi_prices p
  JOIN tmp_series_mad m
    ON m.commodity_name = p.commodity_name
   AND m.state_name = p.state_name
   AND m.market_name = p.market_name
 WHERE m.mad > 0
   AND abs(p.modal_price - m.median) > {SPIKE_Z} * {MAD_TO_SIGMA} * m.mad
ON CONFLICT (row_id, reason) DO NOTHING
"""

ARRIVALS_SQL = """
INSERT INTO market_intel.arrival_availability
       (state_name, district_name, market_name, commodity_name,
        first_date, last_date, observed_days, arrivals_days,
        arrivals_coverage_pct, has_arrivals, run_id, computed_at)
SELECT state_name, district_name, market_name, commodity_name,
       min(arrival_date), max(arrival_date),
       count(DISTINCT arrival_date),
       count(DISTINCT arrival_date) FILTER (WHERE arrivals_tonnes IS NOT NULL),
       round(100.0 * count(DISTINCT arrival_date) FILTER (WHERE arrivals_tonnes IS NOT NULL)
             / nullif(count(DISTINCT arrival_date), 0), 2),
       count(*) FILTER (WHERE arrivals_tonnes IS NOT NULL) > 0,
       %s, now()
  FROM market_intel.mandi_prices
 GROUP BY 1, 2, 3, 4
"""


def refresh_quarantine(conn, run_id: str) -> Counter:
    """Rebuild the row-level quarantine ledger. Idempotent per run."""
    counts = Counter()
    with conn.cursor() as cur:
        cur.execute("DELETE FROM market_intel.price_quarantine")
        for reason, predicate in RULE_PREDICATES.items():
            cur.execute(
                RULE_SQL.format(columns=COLUMNS, predicate=predicate),
                (reason, run_id),
            )
            counts[reason] = cur.rowcount
        cur.execute(STATS_SQL)
        cur.execute(MAD_SQL)
        cur.execute(SPIKE_SQL, (run_id,))
        counts["price_spike"] = cur.rowcount
    return counts


def refresh_arrivals(conn, run_id: str) -> int:
    """Rebuild per-series arrival availability. Idempotent."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM market_intel.arrival_availability")
        cur.execute(ARRIVALS_SQL, (run_id,))
        return cur.rowcount


def series_without_arrivals(conn, limit: int = 10):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT state_name, market_name, commodity_name, observed_days
                 FROM market_intel.arrival_availability
                WHERE NOT has_arrivals
                ORDER BY observed_days DESC
                LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()


def coverage_summary(conn):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT count(*) AS series,
                      count(*) FILTER (WHERE has_arrivals) AS with_arrivals,
                      coalesce(sum(observed_days), 0) AS observed_days,
                      coalesce(sum(arrivals_days), 0) AS arrivals_days
                 FROM market_intel.arrival_availability"""
        )
        return cur.fetchone()
