"""Coverage and consistency reports (Phase 1)."""
from .normalize import normalize_name


def aggregate_coverage(pairs):
    """Roll pair-level dicts up to one commodity-state summary.

    Each pair dict needs: obs_days, expected_days, is_active, score.
    """
    if not pairs:
        return None
    exp = sum(p["expected_days"] for p in pairs)
    obs = sum(p["obs_days"] for p in pairs)
    scores = [p["score"] for p in pairs if p["score"] is not None]
    return {
        "mandis": len(pairs),
        "active_mandis": sum(1 for p in pairs if p["is_active"]),
        "obs_days": obs,
        "expected_days": exp,
        "missing_day_pct": round((1 - obs / exp) * 100, 2) if exp else None,
        "avg_score": round(sum(scores) / len(scores), 1) if scores else None,
    }


REPORT_SQL = (
    "SELECT cm.commodity_name, st.state_name, min(dq.first_date), max(dq.last_date), "
    "sum(dq.total_observations), "
    "CASE WHEN sum(dq.expected_days) > 0 THEN round((1 - sum(dq.obs_days)::numeric "
    "  / sum(dq.expected_days)) * 100, 2) END, "
    "count(DISTINCT dq.mandi_id), "
    "count(DISTINCT dq.mandi_id) FILTER (WHERE mm.is_active), "
    "max(dq.last_date), round(avg(dq.data_quality_score)::numeric, 1) "
    "FROM commodity_mandi_data_quality dq "
    "JOIN mandi_master mm ON mm.mandi_id = dq.mandi_id "
    "JOIN state_master st ON st.state_id = dq.state_id "
    "JOIN commodity_master cm ON cm.commodity_id = dq.commodity_id "
    "WHERE st.state_name = %s AND cm.commodity_norm = ANY(%s) "
    "GROUP BY 1, 2 ORDER BY 1"
)

HEADERS = ("commodity", "state", "first_date", "last_date", "observations",
           "missing_day_pct", "mandis", "active_mandis", "latest_price_date",
           "dq_score")


def coverage_by_state(conn, commodity_names, state_name="Karnataka"):
    """Coverage rows for canonical commodity names within one state."""
    norms = [normalize_name(n) for n in commodity_names]
    with conn.cursor() as cur:
        cur.execute(REPORT_SQL, (state_name, norms))
        return [dict(zip(HEADERS, row)) for row in cur.fetchall()]


def format_table(rows):
    out = ["| " + " | ".join(HEADERS) + " |",
           "|" + "|".join("---" for _ in HEADERS) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(r[h]) for h in HEADERS) + " |")
    return "\n".join(out)


def name_consistency(conn):
    """Raw spellings that map to one canonical commodity, and mandis with no
    coordinates match in mandi_geo."""
    with conn.cursor() as cur:
        cur.execute("SELECT cm.commodity_name, count(ca.raw_name) "
                    "FROM commodity_master cm JOIN commodity_alias ca "
                    "ON ca.commodity_id = cm.commodity_id "
                    "GROUP BY 1 HAVING count(ca.raw_name) > 1 ORDER BY 2 DESC, 1")
        commodity_variants = cur.fetchall()
        cur.execute("SELECT count(*) FROM mandi_master WHERE NOT geo_matched")
        mandis_unmatched = cur.fetchone()[0]
    return commodity_variants, mandis_unmatched
