"""Per-(commodity, mandi) data-quality pipeline (Phase 1).

Rebuilds commodity_mandi_data_quality from raw data. Checks: missing dates,
duplicates, non-positive prices, extreme outliers (robust z over a trailing
180-day window), missing price components, unit mismatch, stale data, thin
history. Name-consistency checks live in reports.py / master builds.
"""
from collections import Counter, defaultdict
from datetime import timedelta

from statistics import median

WINDOW_DAYS = 180
Z_THRESH = 6.0
MIN_WINDOW = 10
STALE_DAYS = 30
THIN_MIN_OBS = 90
THIN_MIN_DAYS = 90
WEIGHTS = {
    "missing": 35, "dup": 15, "nonpositive": 10, "missing_comp": 10,
    "outlier": 15, "stale": 10, "thin": 5,
}
STATUS_THRESHOLDS = {"good": 85, "fair": 60}


def compute_score(*, missing_day_pct=0.0, dup_pct=0.0, nonpositive_pct=0.0,
                  missing_comp_pct=0.0, outlier_day_pct=0.0, is_stale=False,
                  thin_history=False):
    s = 100.0
    s -= WEIGHTS["missing"] * missing_day_pct
    s -= WEIGHTS["dup"] * dup_pct
    s -= WEIGHTS["nonpositive"] * nonpositive_pct
    s -= WEIGHTS["missing_comp"] * missing_comp_pct
    s -= WEIGHTS["outlier"] * outlier_day_pct
    if is_stale:
        s -= WEIGHTS["stale"]
    if thin_history:
        s -= WEIGHTS["thin"]
    return round(max(0.0, min(100.0, s)), 2)


def duplicate_groups(rows):
    """rows: (commodity, mandi, variety, grade, arrival_date) -> groups >1."""
    counts = Counter(rows)
    return {k: c for k, c in counts.items() if c > 1}


def is_pair_stale(last_date, global_max_date, stale_days=STALE_DAYS):
    if last_date is None or global_max_date is None:
        return False
    return (global_max_date - last_date).days > stale_days


def is_thin_history(total_observations, expected_days,
                    min_obs=THIN_MIN_OBS, min_days=THIN_MIN_DAYS):
    return total_observations < min_obs or expected_days < min_days


def trailing_outlier_days(rows, window_days=WINDOW_DAYS, z_thresh=Z_THRESH,
                          min_window=MIN_WINDOW):
    """rows: sorted list of (date, modal_price) for ONE pair.

    Window stats (median/MAD over the trailing `window_days`, refreshed every
    7 days) are applied to each raw row: z = |v - med| / (1.4826 * MAD);
    MAD=0 fallback flags |v - med| > 50% of median. Returns the set of
    flagged dates. Early history (window < min_window) is never flagged.
    """
    flagged = set()
    n = len(rows)
    start = 0
    i = 0
    while i < n:
        block_end = min(i + 7, n)
        cutoff = rows[i][0] - timedelta(days=window_days)
        while start < i and rows[start][0] < cutoff:
            start += 1
        window = [v for (_d, v) in rows[start:i]]
        if len(window) >= min_window:
            med = median(window)
            mad = median([abs(v - med) for v in window])
            for d, v in rows[i:block_end]:
                if med is None or med == 0:
                    continue
                if mad > 0:
                    z = abs(v - med) / (1.4826 * mad)
                else:
                    z = z_thresh + 1.0 if abs(v - med) > 0.5 * med else 0.0
                if z > z_thresh:
                    flagged.add(d)
        i = block_end
    return flagged


def _filter(commodity):
    return " AND mp.commodity_name = %s" if commodity else (commodity,)


def refresh_outlier_flags(conn, commodity=None):
    """Recompute t_outlier_days (temp): (commodity_id, mandi_id, price_date)."""
    extra = " AND mp.commodity_name = %s" if commodity else ""
    params = (commodity,) if commodity else ()
    with conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE IF NOT EXISTS t_outlier_days ("
                    "commodity_id integer, mandi_id integer, price_date date, "
                    "PRIMARY KEY (commodity_id, mandi_id, price_date))")
        cur.execute("TRUNCATE t_outlier_days")
        cur.execute("SELECT state_name FROM market_intel.mandi_prices WHERE state_name IS NOT NULL"
                    + (" AND commodity_name = %s" if commodity else "") + " GROUP BY 1",
                    params)
        states = [r[0] for r in cur.fetchall()]
        for state in states:
            cur.execute(
                "SELECT ca.commodity_id, mm.mandi_id, mp.arrival_date, mp.modal_price "
                "FROM market_intel.mandi_prices mp "
                "JOIN commodity_alias ca ON ca.raw_name = mp.commodity_name "
                "JOIN state_master sm ON sm.state_norm = fpi_norm(mp.state_name) "
                "JOIN mandi_master mm ON mm.state_id = sm.state_id "
                "  AND mm.mandi_norm = fpi_norm(mp.market_name) "
                "WHERE mp.state_name = %s AND mp.modal_price IS NOT NULL" + extra +
                " ORDER BY 1, 2, 3", (state, *params))
            pairs = defaultdict(list)
            for cid, mid, d, v in cur.fetchall():
                pairs[(cid, mid)].append((d, float(v)))
            out = [(cid, mid, d)
                   for (cid, mid), rows in pairs.items()
                   for d in trailing_outlier_days(rows)]
            if out:
                cur.executemany(
                    "INSERT INTO t_outlier_days VALUES (%s, %s, %s) "
                    "ON CONFLICT DO NOTHING", out)


def _outlier_temp_ready(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('t_outlier_days') IS NOT NULL")
        if not cur.fetchone()[0]:
            return False
        cur.execute("SELECT EXISTS (SELECT 1 FROM t_outlier_days)")
        return cur.fetchone()[0]


_PAIR_STATS_SQL = (
    "INSERT INTO commodity_mandi_data_quality "
    "(commodity_id, mandi_id, state_id, first_date, last_date, total_observations, "
    " obs_days, expected_days, missing_day_pct, dup_groups, dup_rows, "
    " nonpositive_rows, missing_component_rows) "
    "SELECT commodity_id, mandi_id, min(state_id2), min(arrival_date), max(arrival_date), "
    "count(*), count(DISTINCT arrival_date), max(arrival_date) - min(arrival_date) + 1, "
    "CASE WHEN max(arrival_date) > min(arrival_date) "
    "     THEN 1 - count(DISTINCT arrival_date)::numeric "
    "          / (max(arrival_date) - min(arrival_date) + 1) ELSE 0 END, "
    "count(DISTINCT (arrival_date, variety, grade)) FILTER (WHERE key_c > 1), "
    "sum(CASE WHEN key_c > 1 THEN 1 ELSE 0 END) "
    "  - count(DISTINCT (arrival_date, variety, grade)) FILTER (WHERE key_c > 1), "
    "count(*) FILTER (WHERE mp.min_price <= 0 OR mp.max_price <= 0 OR mp.modal_price <= 0), "
    "count(*) FILTER (WHERE mp.min_price IS NULL OR mp.max_price IS NULL "
    "                 OR mp.modal_price IS NULL) "
    "FROM (SELECT mp.*, ca.commodity_id, mm.mandi_id, mm.state_id AS state_id2, "
    "      count(*) OVER (PARTITION BY ca.commodity_id, mm.mandi_id, mp.arrival_date, "
    "                     mp.variety, mp.grade) AS key_c "
    "      FROM market_intel.mandi_prices mp "
    "      JOIN commodity_alias ca ON ca.raw_name = mp.commodity_name "
    "      JOIN state_master sm ON sm.state_norm = fpi_norm(mp.state_name) "
    "      JOIN mandi_master mm ON mm.state_id = sm.state_id "
    "        AND mm.mandi_norm = fpi_norm(mp.market_name) "
    "      WHERE true{f}) mp "
    "GROUP BY commodity_id, mandi_id"
)


def run(conn, commodity=None):
    extra = " AND mp.commodity_name = %s" if commodity else ""
    params = (commodity,) if commodity else ()
    if not _outlier_temp_ready(conn):
        refresh_outlier_flags(conn, commodity)
    with conn.transaction():
        with conn.cursor() as cur:
            if commodity:
                cur.execute("DELETE FROM commodity_mandi_data_quality WHERE "
                            "commodity_id IN (SELECT commodity_id FROM commodity_alias "
                            "WHERE raw_name = %s)", (commodity,))
            else:
                cur.execute("TRUNCATE commodity_mandi_data_quality")
                cur.execute("UPDATE mandi_master SET data_quality_status = 'unknown'")
            cur.execute(_PAIR_STATS_SQL.format(f=extra), params)
            # Outlier day counts from the temp flag table.
            cur.execute("UPDATE commodity_mandi_data_quality dq SET outlier_days = o.n "
                        "FROM (SELECT commodity_id, mandi_id, count(*) n "
                        "      FROM t_outlier_days GROUP BY 1, 2) o "
                        "WHERE dq.commodity_id = o.commodity_id AND dq.mandi_id = o.mandi_id")
            # Unit mismatch: pair median modal off by >10x from commodity median.
            cur.execute(
                "UPDATE commodity_mandi_data_quality dq SET unit_mismatch = true "
                "FROM (SELECT c.commodity_id, c.gmed, p.mandi_id, p.med FROM "
                " (SELECT commodity_id, percentile_cont(0.5) WITHIN GROUP "
                "  (ORDER BY modal_price) gmed FROM market_intel.mandi_prices mp "
                "  JOIN commodity_alias ca ON ca.raw_name = mp.commodity_name "
                "  WHERE mp.modal_price > 0" + extra + " GROUP BY 1) c "
                " JOIN (SELECT ca.commodity_id, mm.mandi_id, "
                "  percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) med "
                "  FROM market_intel.mandi_prices mp "
                "  JOIN commodity_alias ca ON ca.raw_name = mp.commodity_name "
                "  JOIN state_master sm ON sm.state_norm = fpi_norm(mp.state_name) "
                "  JOIN mandi_master mm ON mm.state_id = sm.state_id "
                "    AND mm.mandi_norm = fpi_norm(mp.market_name) "
                "  WHERE mp.modal_price > 0" + extra + " GROUP BY 1, 2) p "
                " USING (commodity_id)) u "
                "WHERE dq.commodity_id = u.commodity_id AND dq.mandi_id = u.mandi_id "
                "AND u.med > 0 AND u.gmed > 0 "
                "AND (u.med > 10 * u.gmed OR u.med < 0.1 * u.gmed)", params)
            # Stale / thin flags and the score, computed with compute_score().
            cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
            gmax = cur.fetchone()[0]
            cur.execute("SELECT commodity_id, mandi_id, missing_day_pct, total_observations, "
                        "expected_days, dup_rows, nonpositive_rows, missing_component_rows, "
                        "outlier_days, last_date FROM commodity_mandi_data_quality")
            updates = []
            for (cid, mid, miss, total, expected, dup, nonpos, missing_c, out_d,
                 last_date) in cur.fetchall():
                stale = is_pair_stale(last_date, gmax)
                thin = is_thin_history(total, expected)
                obs_days = max(int(round((expected or 0) * (1 - float(miss or 0)))), 1)
                score = compute_score(
                    missing_day_pct=float(miss or 0),
                    dup_pct=dup / total if total else 0.0,
                    nonpositive_pct=nonpos / total if total else 0.0,
                    missing_comp_pct=missing_c / total if total else 0.0,
                    outlier_day_pct=min(out_d / obs_days, 1.0),
                    is_stale=stale, thin_history=thin)
                updates.append((stale, thin, score, cid, mid))
            cur.executemany(
                "UPDATE commodity_mandi_data_quality SET is_stale = %s, "
                "thin_history = %s, data_quality_score = %s, checked_at = now() "
                "WHERE commodity_id = %s AND mandi_id = %s", updates)
            # Roll the pair scores up to the mandi DQ status.
            cur.execute(
                "UPDATE mandi_master mm SET data_quality_status = s.st FROM ("
                "SELECT mandi_id, CASE WHEN avg(data_quality_score) >= 85 THEN 'good' "
                "WHEN avg(data_quality_score) >= 60 THEN 'fair' ELSE 'poor' END st "
                "FROM commodity_mandi_data_quality GROUP BY 1) s "
                "WHERE mm.mandi_id = s.mandi_id")
