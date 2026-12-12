"""mandi_geo link ledger (Phase 2).

One row per (state, district, market) triple in the canonical store, matched to
public.mandi_geo where a row exists. Unmatched triples are written with
matched = false and a match_method that names why, so the gap is queried rather
than inferred from a left join.

A mandi is matched only inside its own district: mandi names repeat across
districts (Gazipur exists in both Hapur and Ghazipur), and taking the first
same-named mandi in the state would put Ghazipur's arrivals on Hapur's
coordinates. When the only same-named mandi sits in another district the triple
is reported as unmatched_geo_district instead, so the miss is visible.
"""
from collections import Counter

TRIPLES_SQL = """
WITH triples AS (
    SELECT state_name, district_name, market_name, count(*) AS row_count,
           public.fpi_norm(state_name) AS state_norm,
           public.fpi_norm(district_name) AS district_norm,
           public.fpi_norm(market_name) AS mandi_norm
      FROM market_intel.mandi_prices
     WHERE state_name IS NOT NULL AND district_name IS NOT NULL
       AND market_name IS NOT NULL
     GROUP BY 1, 2, 3
), geo AS (
    -- fpi_norm once per mandi_geo row, not once per (triple, mandi) pair
    SELECT g.mandi, g.state, g.district, g.lat, g.lon,
           public.fpi_norm(g.state) AS state_norm,
           public.fpi_norm(g.mandi) AS mandi_norm,
           public.fpi_norm(coalesce(g.district, '')) AS district_norm
      FROM public.mandi_geo g
     WHERE g.state IS NOT NULL AND g.mandi IS NOT NULL
), geo_states AS (
    SELECT DISTINCT state_norm FROM geo
)
SELECT t.state_name, t.district_name, t.market_name,
       g.state, g.district, g.mandi,
       g.lat, g.lon,
       g.mandi IS NOT NULL AS matched,
       CASE
           WHEN g.mandi IS NULL AND gs.state_norm IS NULL THEN 'unmatched_geo_state'
           WHEN g.mandi IS NULL AND o.present IS NOT NULL THEN 'unmatched_geo_district'
           WHEN g.mandi IS NULL THEN 'unmatched_geo_mandi'
           WHEN g.mandi = t.market_name AND g.state = t.state_name
                AND coalesce(g.district, '') = t.district_name THEN 'exact'
           ELSE 'normalized'
       END AS match_method,
       t.row_count
  FROM triples t
  LEFT JOIN geo_states gs ON gs.state_norm = t.state_norm
  LEFT JOIN LATERAL (
        SELECT g.mandi, g.state, g.district, g.lat, g.lon
          FROM geo g
         WHERE g.state_norm = t.state_norm
           AND g.mandi_norm = t.mandi_norm
           AND (g.district IS NULL OR g.district_norm = t.district_norm)
         ORDER BY (g.district_norm = t.district_norm) DESC, g.mandi
         LIMIT 1
       ) g ON true
  LEFT JOIN LATERAL (
        SELECT 1 AS present
          FROM geo g
         WHERE g.state_norm = t.state_norm
           AND g.mandi_norm = t.mandi_norm
           AND g.district IS NOT NULL
           AND g.district_norm <> t.district_norm
         LIMIT 1
       ) o ON true
"""

INSERT_SQL = """
INSERT INTO public.mandi_geo_link
       (state_name, district_name, market_name, geo_state, geo_district,
        geo_mandi, lat, lon, matched, match_method, row_count, refreshed_at)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
"""


def refresh(conn) -> Counter:
    """Rebuild the link ledger from the canonical store. Idempotent."""
    with conn.cursor() as cur:
        cur.execute(TRIPLES_SQL)
        rows = cur.fetchall()
    if not rows:
        return Counter()
    with conn.cursor() as cur:
        cur.execute("DELETE FROM public.mandi_geo_link")
        cur.executemany(INSERT_SQL, rows)
    return Counter(r[9] for r in rows)


def unmatched(conn, limit: int = 20):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT state_name, district_name, market_name, match_method, row_count
                 FROM public.mandi_geo_link
                WHERE NOT matched
                ORDER BY row_count DESC, state_name, market_name
                LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()


def summary(conn):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT matched, match_method, count(*) AS triples, sum(row_count) AS rows
                 FROM public.mandi_geo_link
                GROUP BY 1, 2
                ORDER BY 1 DESC, 3 DESC"""
        )
        return cur.fetchall()
