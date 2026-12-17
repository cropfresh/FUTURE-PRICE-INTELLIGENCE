"""Build daily_mandi_price_aggregates from the canonical price store (Phase 1).

One row per (commodity, mandi, day): min/max across the day's variety/grade
rows, median modal price, observation count, pair DQ score, outlier and
stale flags. arrival_quantity stays NULL (source has no arrivals). The table
is fully rebuilt per run; raw data is only read.
"""
from . import dq


def run(conn, commodity=None):
    extra = " AND mp.commodity_name = %s" if commodity else ""
    params = (commodity,) if commodity else ()
    if not dq._outlier_temp_ready(conn):
        dq.refresh_outlier_flags(conn, commodity)
    with conn.transaction():
        with conn.cursor() as cur:
            if commodity:
                cur.execute("DELETE FROM daily_mandi_price_aggregates WHERE "
                            "commodity_id IN (SELECT commodity_id FROM commodity_alias "
                            "WHERE raw_name = %s)", (commodity,))
            else:
                cur.execute("TRUNCATE daily_mandi_price_aggregates")
            cur.execute(
                "INSERT INTO daily_mandi_price_aggregates "
                "(commodity_id, state_id, district_id, mandi_id, price_date, min_price, "
                " max_price, modal_price, arrival_quantity, observation_count, "
                " data_quality_score, is_outlier, is_stale) "
                "SELECT g.commodity_id, g.state_id, g.district_id, g.mandi_id, g.price_date, "
                "g.min_price, g.max_price, g.modal_price, NULL, g.observation_count, "
                "dq.data_quality_score, "
                "COALESCE(o.price_date IS NOT NULL, false), "
                "COALESCE(g.price_date - lag(g.price_date) OVER w >= 7, false) "
                "FROM (SELECT ca.commodity_id, "
                "mode() WITHIN GROUP (ORDER BY sm.state_id) state_id, "
                "mode() WITHIN GROUP (ORDER BY dm.district_id) district_id, "
                "mm.mandi_id, "
                "mp.arrival_date price_date, min(mp.min_price) min_price, "
                "max(mp.max_price) max_price, "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY mp.modal_price) modal_price, "
                "count(*) observation_count "
                "FROM market_intel.mandi_prices mp "
                "JOIN commodity_alias ca ON ca.raw_name = mp.commodity_name "
                "JOIN state_master sm ON sm.state_norm = fpi_norm(mp.state_name) "
                "JOIN mandi_master mm ON mm.state_id = sm.state_id "
                "  AND mm.mandi_norm = fpi_norm(mp.market_name) "
                "LEFT JOIN district_master dm ON dm.state_id = sm.state_id "
                "  AND dm.district_norm = fpi_norm(mp.district_name) "
                "WHERE true" + extra + " "
                "GROUP BY ca.commodity_id, mm.mandi_id, mp.arrival_date) g "
                "LEFT JOIN t_outlier_days o ON o.commodity_id = g.commodity_id "
                "  AND o.mandi_id = g.mandi_id AND o.price_date = g.price_date "
                "LEFT JOIN commodity_mandi_data_quality dq ON dq.commodity_id = g.commodity_id "
                "  AND dq.mandi_id = g.mandi_id "
                "WINDOW w AS (PARTITION BY g.commodity_id, g.mandi_id ORDER BY g.price_date)",
                params)
            return cur.rowcount
