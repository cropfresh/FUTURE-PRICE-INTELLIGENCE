"""Build Phase 1 master tables from the canonical price store (additive, idempotent).

Rebuilds state_master, district_master, commodity_master (+ commodity_alias)
and mandi_master (coordinates from mandi_geo, is_active derived). Raw data is
only ever read.
"""
from .normalize import (
    COMMODITY_ALIAS_OVERRIDES,
    canonical_state,
    choose_canonical,
    group_by_norm,
    normalize_name,
)

ACTIVE_WINDOW_DAYS = 30


def _rows(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall()


def build_state_master(cur, commodity=None):
    sql = ("SELECT mp.state_name, count(*) FROM market_intel.mandi_prices mp "
           "WHERE mp.state_name IS NOT NULL")
    if commodity:
        sql += " AND mp.commodity_name = %s"
    sql += " GROUP BY 1"
    for raw, _cnt in _rows(cur, sql, (commodity,) if commodity else ()):
        name = canonical_state(raw)
        cur.execute(
            "INSERT INTO state_master (state_name, state_norm) VALUES (%s, %s) "
            "ON CONFLICT (state_norm) DO UPDATE SET state_name = EXCLUDED.state_name",
            (name, normalize_name(name)),
        )


def build_district_master(cur, commodity=None):
    sql = ("SELECT mp.state_name, mp.district_name, count(*) FROM market_intel.mandi_prices mp "
           "WHERE mp.state_name IS NOT NULL AND mp.district_name IS NOT NULL")
    if commodity:
        sql += " AND mp.commodity_name = %s"
    sql += " GROUP BY 1, 2"
    state_ids = dict(_rows(cur, "SELECT state_norm, state_id FROM state_master"))
    for raw_state, raw_district, cnt in _rows(cur, sql, (commodity,) if commodity else ()):
        sid = state_ids.get(normalize_name(canonical_state(raw_state)))
        if sid is None:
            continue
        name = str(raw_district).strip()
        cur.execute(
            "INSERT INTO district_master (state_id, district_name, district_norm) "
            "VALUES (%s, %s, %s) ON CONFLICT (state_id, district_norm) "
            "DO UPDATE SET district_name = EXCLUDED.district_name",
            (sid, name, normalize_name(name)),
        )


def build_commodity_master(cur, commodity=None):
    sql = "SELECT mp.commodity_name, count(*) FROM market_intel.mandi_prices mp WHERE true"
    if commodity:
        sql += " AND mp.commodity_name = %s"
    sql += " GROUP BY 1"
    for norm, variants in group_by_norm(_rows(cur, sql, (commodity,) if commodity else ())).items():
        display = COMMODITY_ALIAS_OVERRIDES.get(norm) or choose_canonical(variants)
        cur.execute(
            "INSERT INTO commodity_master (commodity_name, commodity_norm) "
            "VALUES (%s, %s) ON CONFLICT (commodity_norm) DO UPDATE SET "
            "commodity_name = EXCLUDED.commodity_name, updated_at = now() "
            "RETURNING commodity_id",
            (display, norm),
        )
        (cid,) = cur.fetchone()
        for raw, _cnt in variants:
            cur.execute(
                "INSERT INTO commodity_alias (raw_name, commodity_id) VALUES (%s, %s) "
                "ON CONFLICT (raw_name) DO UPDATE SET commodity_id = EXCLUDED.commodity_id",
                (str(raw).strip(), cid),
            )


def build_mandi_master(cur, commodity=None):
    sql = ("SELECT mp.state_name, mp.market_name, mp.district_name, count(*) "
           "FROM market_intel.mandi_prices mp "
           "WHERE mp.state_name IS NOT NULL AND mp.market_name IS NOT NULL")
    if commodity:
        sql += " AND mp.commodity_name = %s"
    sql += " GROUP BY 1, 2, 3"
    state_ids = dict(_rows(cur, "SELECT state_norm, state_id FROM state_master"))
    district_ids = {
        (sid, dn): did
        for sid, dn, did in _rows(cur, "SELECT state_id, district_norm, district_id FROM district_master")
    }
    mandi_groups = {}
    district_raw = {}
    for raw_state, raw_mandi, raw_district, cnt in _rows(cur, sql, (commodity,) if commodity else ()):
        key = (normalize_name(canonical_state(raw_state)), normalize_name(raw_mandi))
        mandi_groups.setdefault(key, []).append((str(raw_mandi).strip(), cnt))
        if raw_district is not None:
            district_raw.setdefault(key, []).append((str(raw_district).strip(), cnt))
    for (snorm, mnorm), variants in mandi_groups.items():
        sid = state_ids.get(snorm)
        if sid is None:
            continue
        display = choose_canonical(variants)
        d_raw = district_raw.get(key := (snorm, mnorm), [])
        did = district_ids.get((sid, normalize_name(choose_canonical(d_raw)))) if d_raw else None
        cur.execute(
            "INSERT INTO mandi_master (state_id, district_id, mandi_name, mandi_norm) "
            "VALUES (%s, %s, %s, %s) ON CONFLICT (state_id, mandi_norm) DO UPDATE SET "
            "mandi_name = EXCLUDED.mandi_name, district_id = EXCLUDED.district_id",
            (sid, did, display, mnorm),
        )
    # Coordinates from mandi_geo (state + normalized mandi name match).
    cur.execute(
        "UPDATE mandi_master mm SET latitude = g.lat, longitude = g.lon, geo_matched = true "
        "FROM mandi_geo g WHERE g.mandi IS NOT NULL AND g.state IS NOT NULL "
        "AND fpi_norm(g.mandi) = mm.mandi_norm AND fpi_norm(g.state) = "
        "(SELECT state_norm FROM state_master s WHERE s.state_id = mm.state_id)"
    )
    if not commodity:
        # Active = observed within the last 30 days of global data. One pass:
        # distinct (mandi, state) norms over the 30-day slice, then a join —
        # a correlated EXISTS here re-scans mandi_prices per mandi_master row.
        cur.execute(
            "WITH window_start AS ("
            "  SELECT max(arrival_date) AS dmax FROM market_intel.mandi_prices"
            "), active AS MATERIALIZED ("
            "  SELECT DISTINCT fpi_norm(mp.market_name) AS mandi_norm, "
            "    fpi_norm(mp.state_name) AS state_norm "
            "  FROM market_intel.mandi_prices mp, window_start w "
            "  WHERE mp.arrival_date > w.dmax - INTERVAL '%s days'"
            ") "
            "UPDATE mandi_master mm SET is_active = EXISTS ("
            "  SELECT 1 FROM active a WHERE a.mandi_norm = mm.mandi_norm "
            "  AND a.state_norm = (SELECT state_norm FROM state_master s "
            "    WHERE s.state_id = mm.state_id))" % ACTIVE_WINDOW_DAYS
        )


def run(conn, commodity=None):
    with conn.transaction():
        with conn.cursor() as cur:
            build_state_master(cur, commodity)
            build_district_master(cur, commodity)
            build_commodity_master(cur, commodity)
            build_mandi_master(cur, commodity)
