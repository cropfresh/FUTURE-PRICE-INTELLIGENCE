"""Leakage-safe feature build over the Phase 1 foundation.

Source of keys and prices: public.daily_mandi_price_aggregates (built from
mandi_prices by Phase 1, keyed by commodity/state/district/mandi_master ids,
duplicates already resolved as the median of the day's rows). Variety/grade
attributes are read from raw mandi_prices once per build (read-only) and
resolved through the same master norms Phase 1 used.

SQL-first, chunked per (commodity, state), idempotent upsert into
features.price_features. Row semantics (see spec.py for the contract):

- Output rows exist ONLY on observed aggregate dates (modelling dates) —
  rows are never invented for unobserved dates.
- Every key must exist in the Phase 1 masters; aggregates with NULL
  district_id fail the build loudly instead of dropping rows.
- Rolling windows are trailing RANGE frames on a day integer
  ([T-w, T-1] over observed rows, gap-tolerant), never centred.
"""

import argparse
import datetime as dt
import json
import time
from pathlib import Path

from . import calendar_seed, gate, metadata, spec

_REPO_ROOT = Path(__file__).resolve().parents[3]
DDL_PATH = _REPO_ROOT / "db" / "init" / "010_phase2_feature_pipeline.sql"
# Phase 3 signals live in idempotent migrations so a live database converges
# without a rebuild; they are applied on every run, after the base DDL.
MIGRATION_PATHS = (
    _REPO_ROOT / "db" / "migrations" / "014_phase3_feature_signals.up.sql",
    _REPO_ROOT / "db" / "migrations" / "035_feature_origin_signals.up.sql",
    _REPO_ROOT / "db" / "migrations" / "036_weather_futures_features.up.sql",
)

# Origin lag (days) for the dated signal joins: weather obs_date and futures
# trade_date are read at <= T - SOURCE_LAG (REQ-17/18, INV-2).
SOURCE_LAG = spec.AS_OF_LAG_DAYS

_DAY0 = "DATE '1970-01-01'"


def ensure_schema(conn) -> None:
    """Apply the feature-store DDL and its migrations (idempotent)."""
    conn.execute(DDL_PATH.read_text())
    for path in MIGRATION_PATHS:
        # psql metacommands (\set) are not SQL: drop them for the driver.
        migration = "\n".join(
            line for line in path.read_text().splitlines()
            if not line.lstrip().startswith("\\")
        )
        conn.execute(migration)


def _chunks(conn, commodities, states):
    where = ["1=1"]
    if commodities:
        where.append("commodity_id = ANY(%(commodities)s::int[])")
    if states:
        where.append("state_id = ANY(%(states)s::int[])")
    return conn.execute(
        f"""SELECT DISTINCT commodity_id, state_id
            FROM public.daily_mandi_price_aggregates
            WHERE {' AND '.join(where)}
            ORDER BY 1, 2""",
        {"commodities": commodities, "states": states},
    ).fetchall()


def _resolve_scope(conn, commodities, states):
    """Accept canonical names or ids; return (ids, ids)."""
    def resolve(values, table, name_col, id_col):
        if not values:
            return None
        ids = []
        for v in values:
            row = conn.execute(
                f"""SELECT {id_col} FROM public.{table}
                    WHERE {id_col}::text = %(v)s OR {name_col} = %(v)s
                       OR {name_col} ILIKE %(pat)s""",
                {"v": str(v), "pat": f"%{v}%"},
            ).fetchone()
            if row is None:
                raise ValueError(f"no {table} row for {v!r}")
            ids.append(row[0])
        return ids

    return (resolve(commodities, "commodity_master", "commodity_name", "commodity_id"),
            resolve(states, "state_master", "state_name", "state_id"))


def _assert_scope_clean(conn, commodities, states) -> None:
    """Fail loudly when the aggregates hold keys the masters do not cover."""
    broken = conn.execute(
        """SELECT count(*) FROM public.daily_mandi_price_aggregates a
           WHERE (%(commodities)s::int[] IS NULL OR a.commodity_id = ANY(%(commodities)s::int[]))
             AND (%(states)s::int[] IS NULL OR a.state_id = ANY(%(states)s::int[]))
             AND (a.district_id IS NULL
                  OR NOT EXISTS (SELECT 1 FROM public.commodity_master c WHERE c.commodity_id = a.commodity_id)
                  OR NOT EXISTS (SELECT 1 FROM public.state_master s WHERE s.state_id = a.state_id)
                  OR NOT EXISTS (SELECT 1 FROM public.district_master d WHERE d.district_id = a.district_id)
                  OR NOT EXISTS (SELECT 1 FROM public.mandi_master m WHERE m.mandi_id = a.mandi_id))""",
        {"commodities": commodities, "states": states},
    ).fetchone()[0]
    if broken:
        raise ValueError(
            f"{broken} aggregate rows in scope have NULL district_id or ids "
            "missing from the Phase 1 masters (rebuild the Phase 1 aggregates)")


_TEMP_TABLES = """
CREATE TEMP TABLE IF NOT EXISTS chunk_src (
    mandi_id integer, district_id integer, state_id integer,
    day_value integer, arrival_date date, modal_price numeric,
    arrivals double precision,
    variety text, grade text, ingested_day integer
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_chunk_src ON chunk_src (mandi_id, day_value);
CREATE TEMP TABLE IF NOT EXISTS nbr_src (
    mandi_id integer, day_value integer, modal_price numeric
);
CREATE TEMP TABLE IF NOT EXISTS nbr_daily (
    chunk_mandi integer, day_value integer, s numeric, c bigint
);
CREATE TEMP TABLE IF NOT EXISTS raw_attrs (
    mandi_id integer, day_value integer,
    variety text, grade text, ingested_day integer
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_raw_attrs ON raw_attrs (mandi_id, day_value);
CREATE TEMP TABLE IF NOT EXISTS gap_src (
    mandi_id integer, day_value integer
);
CREATE INDEX IF NOT EXISTS ix_gap_src ON gap_src (mandi_id, day_value);
CREATE TEMP TABLE IF NOT EXISTS chunk_signals (
    mandi_id integer, day_value integer,
    rain_7d_mm double precision, rain_30d_mm double precision,
    tmax_c double precision, tmin_c double precision,
    rain_cum_year_mm double precision, rain_cum_monsoon_mm double precision,
    rain_cum_anomaly_pct double precision, temp_cum_anomaly_c double precision,
    futures_present boolean, futures_last_price numeric,
    futures_days_to_expiry integer, futures_curve_slope_pct double precision,
    w_src date, f_src date
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_chunk_signals ON chunk_signals (mandi_id, day_value);
CREATE TEMP TABLE IF NOT EXISTS chunk_prov (
    block text, origin date, max_source date
);
"""

_GAP_SRC_LOAD = """
INSERT INTO gap_src (mandi_id, day_value)
SELECT mm.mandi_id, (g.gap_end - DATE '1970-01-01')::int
FROM market_intel.calendar_gaps g
JOIN public.state_master sm
  ON sm.state_norm = public.fpi_norm(g.state_name)
JOIN public.district_master dd
  ON dd.state_id = sm.state_id
 AND dd.district_norm = public.fpi_norm(g.district_name)
JOIN public.mandi_master mm
  ON mm.district_id = dd.district_id
 AND mm.mandi_norm = public.fpi_norm(g.market_name)
JOIN public.commodity_master cm
  ON cm.commodity_id = %(cid)s
 AND cm.commodity_norm = public.fpi_norm(g.commodity_name)
WHERE g.gap_end IS NOT NULL
"""

_RAW_ATTRS_LOAD = f"""
INSERT INTO raw_attrs (mandi_id, day_value, variety, grade, ingested_day)
SELECT mandi_id, day_value, variety, grade, ingested_day
FROM (
  SELECT mm.mandi_id,
         (mp.arrival_date - {_DAY0})::int AS day_value,
         mp.variety, mp.grade,
         (mp.ingested_at::date - {_DAY0})::int AS ingested_day,
         row_number() OVER (PARTITION BY mm.mandi_id, mp.arrival_date
                            ORDER BY mp.ingested_at DESC NULLS LAST) AS rn
  FROM public.mandi_prices mp
  JOIN public.state_master sm
    ON sm.state_norm = public.fpi_norm(mp.state)
  JOIN public.district_master dd
    ON dd.state_id = sm.state_id
   AND dd.district_norm = public.fpi_norm(mp.district)
  JOIN public.mandi_master mm
    ON mm.district_id = dd.district_id
   AND mm.mandi_norm = public.fpi_norm(mp.mandi)
  WHERE public.fpi_norm(mp.commodity) =
        (SELECT c.commodity_norm FROM public.commodity_master c
         WHERE c.commodity_id = %(cid)s)
    AND (mp.variety IS NOT NULL OR mp.grade IS NOT NULL
         OR mp.ingested_at IS NOT NULL)
) q
WHERE q.rn = 1
ON CONFLICT (mandi_id, day_value) DO NOTHING
"""

_CHUNK_SRC_LOAD = f"""
INSERT INTO chunk_src
    (mandi_id, district_id, state_id, day_value, arrival_date,
     modal_price, arrivals, variety, grade, ingested_day)
SELECT a.mandi_id, a.district_id, a.state_id,
       (a.price_date - {_DAY0})::int, a.price_date,
       a.modal_price, a.arrival_quantity,
       ra.variety, ra.grade, ra.ingested_day
FROM public.daily_mandi_price_aggregates a
LEFT JOIN raw_attrs ra
  ON ra.mandi_id = a.mandi_id
 AND ra.day_value = (a.price_date - {_DAY0})::int
WHERE a.commodity_id = %(cid)s AND a.state_id = %(sid)s
"""

_NBR_SRC_LOAD = """
INSERT INTO nbr_src (mandi_id, day_value, modal_price)
SELECT a.mandi_id, (a.price_date - DATE '1970-01-01')::int, a.modal_price
FROM public.daily_mandi_price_aggregates a
WHERE a.commodity_id = %(cid)s
"""

# Weather (REQ-17) and futures (REQ-18) signals per (mandi, day), joined at
# origin lag: weather obs_date and futures trade_date at <= T - lag. The
# chosen weather region is the district row when that district has weather
# rows at <= cutoff, else the state row (district load re-slices later).
_SIGNALS_LOAD = """
INSERT INTO chunk_signals (
    mandi_id, day_value,
    rain_7d_mm, rain_30d_mm, tmax_c, tmin_c,
    rain_cum_year_mm, rain_cum_monsoon_mm,
    rain_cum_anomaly_pct, temp_cum_anomaly_c,
    futures_present, futures_last_price, futures_days_to_expiry,
    futures_curve_slope_pct, w_src, f_src)
SELECT s.mandi_id, s.day_value,
       w7.rain, w30.rain, wx.tmax, wx.tmin,
       sv.cum_year, sv.cum_monsoon,
       ran.anom, tan.anom,
       (fx.trade_date IS NOT NULL),
       CASE WHEN fx.price IS NOT NULL THEN fx.price::numeric END,
       CASE WHEN fx.price IS NOT NULL
            THEN (fx.contract_expiry - fx.trade_date)::int END,
       CASE WHEN fr.n_contracts >= 2 AND fx.price IS NOT NULL
                 AND fx.price <> 0 AND fr.far_price IS NOT NULL
            THEN ((fr.far_price - fx.price) / fx.price * 100)::double precision
       END,
       wx.last_obs, fx.trade_date
FROM chunk_src s
LEFT JOIN LATERAL (
    SELECT dd.district_name AS dname, sm.state_name AS sname
    FROM public.mandi_master mm
    JOIN public.district_master dd ON dd.district_id = mm.district_id
    JOIN public.state_master sm ON sm.state_id = dd.state_id
    WHERE mm.mandi_id = s.mandi_id
) k ON true
LEFT JOIN LATERAL (
    SELECT w.region_type AS rtype, w.region_name AS rname
    FROM features.weather_daily w
    WHERE w.obs_date <= s.arrival_date - %(wlag)s
      AND ((w.region_type = 'district'
            AND public.fpi_norm(w.region_name) = public.fpi_norm(k.dname))
        OR (w.region_type = 'state'
            AND public.fpi_norm(w.region_name) = public.fpi_norm(k.sname)))
    GROUP BY w.region_type, w.region_name
    ORDER BY (w.region_type = 'district') DESC, w.region_name
    LIMIT 1
) wp ON true
LEFT JOIN LATERAL (
    SELECT sum(w.rainfall_mm)::double precision AS rain
    FROM features.weather_daily w
    WHERE w.region_type = wp.rtype AND w.region_name = wp.rname
      AND w.obs_date BETWEEN s.arrival_date - 7 AND s.arrival_date - %(wlag)s
) w7 ON true
LEFT JOIN LATERAL (
    SELECT sum(w.rainfall_mm)::double precision AS rain
    FROM features.weather_daily w
    WHERE w.region_type = wp.rtype AND w.region_name = wp.rname
      AND w.obs_date BETWEEN s.arrival_date - 30 AND s.arrival_date - %(wlag)s
) w30 ON true
LEFT JOIN LATERAL (
    SELECT w.temp_max_c::double precision AS tmax,
           w.temp_min_c::double precision AS tmin,
           w.obs_date AS last_obs
    FROM features.weather_daily w
    WHERE w.region_type = wp.rtype AND w.region_name = wp.rname
      AND w.obs_date <= s.arrival_date - %(wlag)s
    ORDER BY w.obs_date DESC
    LIMIT 1
) wx ON true
LEFT JOIN LATERAL (
    SELECT v.rainfall_cum_year_mm::double precision AS cum_year,
           v.rainfall_cum_monsoon_mm::double precision AS cum_monsoon
    FROM features.v_weather_seasonal v
    WHERE v.region_type = wp.rtype AND v.region_name = wp.rname
      AND v.obs_date = wx.last_obs
) sv ON true
LEFT JOIN LATERAL (
    SELECT make_date(
               extract(year FROM wx.last_obs)::int
               - CASE WHEN extract(month FROM wx.last_obs) < 6 THEN 1 ELSE 0 END,
               6, 1) AS mstart
) ms ON true
LEFT JOIN LATERAL (
    SELECT CASE WHEN sv.cum_monsoon IS NOT NULL AND pr.rain_avg IS NOT NULL
                THEN ((sv.cum_monsoon / NULLIF(pr.rain_avg, 0)) - 1) * 100
           END AS anom
    FROM (SELECT avg(v.rainfall_cum_monsoon_mm) AS rain_avg
            FROM features.v_weather_seasonal v
           WHERE v.region_type = wp.rtype AND v.region_name = wp.rname
             AND extract(month FROM v.obs_date) = extract(month FROM wx.last_obs)
             AND extract(day FROM v.obs_date) = extract(day FROM wx.last_obs)
             AND extract(year FROM v.obs_date) < extract(year FROM wx.last_obs)
         ) pr
) ran ON true
LEFT JOIN LATERAL (
    SELECT (cur.tavg - pt.pavg)::double precision AS anom
    FROM (SELECT avg(w.temp_max_c) AS tavg
            FROM features.weather_daily w
           WHERE w.region_type = wp.rtype AND w.region_name = wp.rname
             AND w.obs_date BETWEEN ms.mstart AND wx.last_obs) cur,
         (SELECT avg(y.ymean) AS pavg
            FROM generate_series(1, 10) AS g(k)
            CROSS JOIN LATERAL (
              SELECT avg(w.temp_max_c) AS ymean
                FROM features.weather_daily w
               WHERE w.region_type = wp.rtype AND w.region_name = wp.rname
                 AND w.obs_date BETWEEN
                       (ms.mstart - make_interval(years => g.k))::date
                   AND (wx.last_obs - make_interval(years => g.k))::date
            ) y) pt
) tan ON true
LEFT JOIN LATERAL (
    SELECT f.trade_date, f.price, f.contract_expiry
    FROM features.futures_daily f
    WHERE f.commodity = (
            SELECT m.market_symbol
            FROM features.futures_commodity_map m
            JOIN public.commodity_master cm
              ON lower(m.commodity_name) = lower(cm.commodity_name)
            WHERE cm.commodity_id = %(cid)s
            LIMIT 1)
      AND f.trade_date <= s.arrival_date - %(flag)s
    ORDER BY f.trade_date DESC, f.contract_expiry ASC
    LIMIT 1
) fx ON true
LEFT JOIN LATERAL (
    SELECT f2.price AS far_price, count(*) OVER () AS n_contracts
    FROM features.futures_daily f2
    WHERE f2.commodity = (
            SELECT m.market_symbol
            FROM features.futures_commodity_map m
            JOIN public.commodity_master cm
              ON lower(m.commodity_name) = lower(cm.commodity_name)
            WHERE cm.commodity_id = %(cid)s
            LIMIT 1)
      AND f2.trade_date = fx.trade_date
    ORDER BY f2.contract_expiry DESC
    LIMIT 1
) fr ON true
"""

# Provenance per origin for the leakage gate: the latest source date the
# chunk's weather/futures joins actually read at that origin.
_PROV_LOAD = """
INSERT INTO chunk_prov (block, origin, max_source)
SELECT 'weather', s.arrival_date, max(cs.w_src)
FROM chunk_signals cs
JOIN chunk_src s ON s.mandi_id = cs.mandi_id AND s.day_value = cs.day_value
GROUP BY s.arrival_date
UNION ALL
SELECT 'futures', s.arrival_date, max(cs.f_src)
FROM chunk_signals cs
JOIN chunk_src s ON s.mandi_id = cs.mandi_id AND s.day_value = cs.day_value
GROUP BY s.arrival_date
"""

# Weather/futures signal columns carried chunk_signals -> win -> rolled ->
# derived -> price_features.
_SIGNAL_COLS = (
    "rain_7d_mm", "rain_30d_mm", "tmax_c", "tmin_c",
    "rain_cum_year_mm", "rain_cum_monsoon_mm",
    "rain_cum_anomaly_pct", "temp_cum_anomaly_c",
    "futures_present", "futures_last_price",
    "futures_days_to_expiry", "futures_curve_slope_pct",
)

# Window names: wh = all history before T; w7..w365 = trailing windows;
# ws7/ws30 = state-pooled trailing windows; ws7b/ws30b = the state baseline
# frames immediately before those windows (for state returns); warr14 =
# [T-14d, T-8d] arrivals baseline for the week-on-week arrivals change.
_WINDOWS = ",\n    ".join(
    [f"wh AS (PARTITION BY s.mandi_id ORDER BY s.day_value "
     f"RANGE BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)"]
    + [f"w{w} AS (PARTITION BY s.mandi_id ORDER BY s.day_value "
       f"RANGE BETWEEN {w} PRECEDING AND 1 PRECEDING)"
       for w in sorted(set(spec.ROLL_WINDOWS) | set(spec.ROLL_MEDIAN_WINDOWS))]
    + [f"ws{w} AS (PARTITION BY s.state_id ORDER BY s.day_value "
       f"RANGE BETWEEN {w} PRECEDING AND 1 PRECEDING)"
       for w in spec.STATE_ROLL_WINDOWS]
    + [f"ws{w}b AS (PARTITION BY s.state_id ORDER BY s.day_value "
       f"RANGE BETWEEN {b['lag_from']} PRECEDING AND {b['lag_to']} PRECEDING)"
       for w, b in spec.STATE_BASE_WINDOWS.items()]
    + ["warr14 AS (PARTITION BY s.mandi_id ORDER BY s.day_value "
       "RANGE BETWEEN 14 PRECEDING AND 8 PRECEDING)"]
)

_LAG_JOINS = "\n    ".join(
    f"LEFT JOIN chunk_src l{k} ON l{k}.mandi_id = s.mandi_id "
    f"AND l{k}.day_value = s.day_value - {k}"
    for k in sorted({1, 2, *spec.LAG_DAYS})
)


def _win_exprs() -> list[str]:
    e = [
        *(f"l{k}.modal_price AS price_lag_{k}d"
          for k in sorted({1, 2, *spec.LAG_DAYS})),
        "l1.arrivals AS arr_last",
        "(l1.arrivals IS NOT NULL) AS arr_present",
        "last_value(s.modal_price) OVER wh AS last_known_price",
        "s.day_value - max(s.day_value) OVER wh AS days_since_last_obs",
        "s.day_value - max(s.ingested_day) OVER wh AS freshness_days",
        "last_value(s.variety) OVER wh AS variety_last",
        "last_value(s.grade) OVER wh AS grade_last",
    ]
    for w in spec.ROLL_WINDOWS:
        aggs = ["avg"] + (["stddev_samp"] if w in spec.STD_WINDOWS else []) + ["min", "max"]
        for a in aggs:
            alias = {"avg": "m", "stddev_samp": "s", "min": "min", "max": "max"}[a]
            e.append(f"{a}(s.modal_price) OVER w{w} AS {alias}{w}")
        e.append(f"count(*) OVER w{w} AS c{w}")
    for w in spec.STATE_ROLL_WINDOWS:
        e.append(f"avg(s.modal_price) OVER ws{w} AS sm{w}")
        e.append(f"count(*) OVER ws{w} AS sc{w}")
    for w, b in spec.STATE_BASE_WINDOWS.items():
        e.append(f"avg(s.modal_price) OVER ws{w}b AS sm{w}b")
        e.append(f"count(*) OVER ws{w}b AS sc{w}b")
    e += [
        # arrivals aggregates over non-null arrival rows only
        "avg(s.arrivals) OVER w7 AS arrm7",
        "count(s.arrivals) OVER w7 AS arrc7",
        "avg(s.arrivals) OVER w30 AS arrm30",
        "count(s.arrivals) OVER w30 AS arrc30",
        "stddev_samp(s.arrivals) OVER w30 AS arrs30",
        "avg(s.arrivals) OVER warr14 AS arrm14b",
        "count(s.arrivals) OVER warr14 AS arrc14b",
        *(f"x.{c}" for c in _SIGNAL_COLS),
    ]
    return e


def _rolled_exprs() -> list[str]:
    e = []
    for w, minp in spec.ROLL_WINDOWS.items():
        e.append(f"(CASE WHEN w.c{w} >= {minp} THEN w.m{w} END) AS roll_mean_{w}d")
        e.append(f"w.c{w} AS obs_count_{w}d")
        if w in spec.ROLL_MEDIAN_WINDOWS:
            # PG has no ordered-set aggregate OVER window: correlated range
            # subquery over the chunk (indexed on mandi_id, day_value).
            e.append(
                f"(SELECT CASE WHEN count(*) >= {minp} THEN "
                f"percentile_cont(0.5) WITHIN GROUP (ORDER BY x.modal_price) END "
                f"FROM chunk_src x WHERE x.mandi_id = w.mandi_id "
                f"AND x.day_value BETWEEN w.day_value - {w} AND w.day_value - 1) "
                f"AS roll_median_{w}d"
            )
        if w in spec.STD_WINDOWS:
            e.append(f"(CASE WHEN w.c{w} >= {minp} THEN w.s{w} END) AS roll_std_{w}d")
        for kind in ("min", "max"):
            e.append(f"(CASE WHEN w.c{w} >= {minp} THEN w.{kind}{w} END) AS roll_{kind}_{w}d")
    for w, minp in spec.STATE_ROLL_WINDOWS.items():
        e.append(f"(CASE WHEN w.sc{w} >= {minp} THEN w.sm{w} END) AS state_roll_mean_{w}d")
    for w, b in spec.STATE_BASE_WINDOWS.items():
        e.append(f"(CASE WHEN w.sc{w}b >= {b['min_periods']} THEN w.sm{w}b END) AS _state_m{w}b")
    e += [
        "w.sc7 AS state_obs_count_7d",
        "w.sc30 AS state_obs_count_30d",
        "mr.n_rep AS state_mandis_reporting_7d",
        # arrivals (spec min-periods: avg7 >= 3, avg30 >= 10, vol30 >= 2)
        "w.arr_last AS arrivals_last",
        "w.arr_present AS arrivals_present",
        "(CASE WHEN w.arrc7 >= 3 THEN w.arrm7 END) AS arrivals_avg_7d",
        "(CASE WHEN w.arrc30 >= 10 THEN w.arrm30 END) AS arrivals_avg_30d",
        "(CASE WHEN w.arrc30 >= 2 THEN w.arrs30 END) AS arrivals_vol_30d",
        "(w.arrc7 = 0) AS arrivals_missing_7d",
        # pass-throughs for the arrivals pct-change in `derived`
        "w.arrm14b AS _arrm14b",
        "w.arrc14b AS _arrc14b",
        "w.last_known_price AS last_known_price",
        "w.days_since_last_obs AS days_since_last_obs",
        "w.freshness_days AS freshness_days",
        "w.variety_last AS variety_last",
        "w.grade_last AS grade_last",
        *(f"w.price_lag_{k}d AS price_lag_{k}d" for k in sorted({1, 2, *spec.LAG_DAYS})),
        *(f"w.{c} AS {c}" for c in _SIGNAL_COLS),
    ]
    return e


def _ratio(num: str, den: str) -> str:
    return f"({num}) / NULLIF(({den}), 0)"


def _derived_exprs() -> dict:
    m7 = "r.roll_mean_7d"
    m30 = "r.roll_mean_30d"
    m90 = "r.roll_mean_90d"
    return {
        "price_change_pct_1d": _ratio("r.price_lag_1d - r.price_lag_2d", "r.price_lag_2d"),
        "price_change_pct_7d": _ratio("r.price_lag_1d - r.price_lag_7d", "r.price_lag_7d"),
        "price_change_pct_14d": _ratio("r.price_lag_1d - r.price_lag_14d", "r.price_lag_14d"),
        "price_change_pct_30d": _ratio("r.price_lag_1d - r.price_lag_30d", "r.price_lag_30d"),
        "momentum_7_30": _ratio(f"{m7} - {m30}", m30),
        "momentum_14_30": _ratio("r.roll_mean_14d - " + m30, m30),
        "momentum_30_90": _ratio(f"{m30} - {m90}", m90),
        "state_ret_7d": _ratio("r.state_roll_mean_7d - r._state_m7b", "r._state_m7b"),
        "state_ret_30d": _ratio("r.state_roll_mean_30d - r._state_m30b", "r._state_m30b"),
        "volatility_cv_7d": _ratio("r.roll_std_7d", m7),
        "volatility_cv_30d": _ratio("r.roll_std_30d", m30),
        "spread_pct_last": _ratio("r.last_known_price - " + m7, m7),
        "arrivals_pct_change_7d": _ratio(
            "r.arrivals_avg_7d - (CASE WHEN r._arrc14b >= 3 THEN r._arrm14b END)",
            "(CASE WHEN r._arrc14b >= 3 THEN r._arrm14b END)"),
        "msp_floor_inr_qtl": "msp.msp_inr_qtl",
        "price_to_msp_ratio": _ratio("r.last_known_price", "msp.msp_inr_qtl"),
        "futures_basis_pct": (
            "(CASE WHEN r.futures_last_price IS NOT NULL "
            "AND r.last_known_price IS NOT NULL AND r.last_known_price <> 0 "
            "THEN ((r.futures_last_price / r.last_known_price) - 1) * 100 END)"
        ),
    }


def _seasonal_exprs() -> dict:
    d = "d.arrival_date"
    return {
        "dow": f"extract(dow from {d})::smallint",
        "dow_mon": f"(extract(dow from {d}) = 1)",
        "dow_tue": f"(extract(dow from {d}) = 2)",
        "dow_wed": f"(extract(dow from {d}) = 3)",
        "dow_thu": f"(extract(dow from {d}) = 4)",
        "dow_fri": f"(extract(dow from {d}) = 5)",
        "dow_sat": f"(extract(dow from {d}) = 6)",
        "is_weekend": f"(extract(dow from {d}) IN (0, 6))",
        "dom": f"extract(day from {d})::smallint",
        "doy": f"extract(doy from {d})::smallint",
        "woy": f"extract(week from {d})::smallint",
        "month": f"extract(month from {d})::smallint",
        "quarter": f"extract(quarter from {d})::smallint",
        "days_to_month_end": (
            f"(extract(day from (date_trunc('month', {d}) + interval '1 month - 1 day')) "
            f"- extract(day from {d}))::smallint"
        ),
        "gap_age_days": (
            "(SELECT d.day_value - max(g.day_value) FROM gap_src g "
            "WHERE g.mandi_id = d.mandi_id AND g.day_value < d.day_value)"
        ),
        "fin_year": f"(extract(year from {d}) + CASE WHEN extract(month from {d}) >= "
                    f"{spec.FY_START_MONTH} THEN 0 ELSE -1 END)::smallint",
        "fin_month": f"((((extract(month from {d})::int - {spec.FY_START_MONTH}) %% 12 "
                     f"+ 12) %% 12) + 1)::smallint",
        "fourier_sin_1": f"sin(2 * pi() * extract(doy from {d}) / {spec.FOURIER_PERIOD_DAYS})",
        "fourier_cos_1": f"cos(2 * pi() * extract(doy from {d}) / {spec.FOURIER_PERIOD_DAYS})",
        "fourier_sin_2": f"sin(4 * pi() * extract(doy from {d}) / {spec.FOURIER_PERIOD_DAYS})",
        "fourier_cos_2": f"cos(4 * pi() * extract(doy from {d}) / {spec.FOURIER_PERIOD_DAYS})",
        "is_sowing_season": f"extract(month from {d})::int = ANY(%(sowing)s)",
        "is_harvest_season": f"extract(month from {d})::int = ANY(%(harvest)s)",
        "is_marketing_window": f"extract(month from {d})::int = ANY(%(marketing)s)",
        "is_peak_window": f"extract(month from {d})::int = ANY(%(peak)s)",
        "crop_calendar_known": "%(crop_known)s",
        "days_to_next_festival": (
            "(SELECT min(f.fest_date) - d.arrival_date FROM features.festival_calendar f "
            "WHERE f.fest_date >= d.arrival_date "
            f"AND f.fest_date - d.arrival_date <= {spec.FESTIVAL_LOOKAHEAD_DAYS} "
            "AND (f.scope = 'national' OR (f.scope = 'state' AND f.state_id = d.state_id)))"
        ),
        "days_since_prev_festival": (
            "(SELECT d.arrival_date - max(f.fest_date) FROM features.festival_calendar f "
            "WHERE f.fest_date <= d.arrival_date "
            f"AND d.arrival_date - f.fest_date <= {spec.FESTIVAL_LOOKAHEAD_DAYS} "
            "AND (f.scope = 'national' OR (f.scope = 'state' AND f.state_id = d.state_id)))"
        ),
        "is_national_festival_3d": (
            "(EXISTS (SELECT 1 FROM features.festival_calendar f WHERE f.scope = 'national' "
            f"AND f.fest_date BETWEEN d.arrival_date - {spec.FESTIVAL_FLAG_DAYS} "
            f"AND d.arrival_date + {spec.FESTIVAL_FLAG_DAYS}))"
        ),
        "is_state_festival_3d": (
            "(EXISTS (SELECT 1 FROM features.festival_calendar f WHERE f.scope = 'state' "
            "AND f.state_id = d.state_id "
            f"AND f.fest_date BETWEEN d.arrival_date - {spec.FESTIVAL_FLAG_DAYS} "
            f"AND d.arrival_date + {spec.FESTIVAL_FLAG_DAYS}))"
        ),
        "festival_lead_7d": (
            "(EXISTS (SELECT 1 FROM features.festival_calendar f "
            f"WHERE f.fest_date BETWEEN d.arrival_date AND d.arrival_date + {spec.FESTIVAL_EDGE_DAYS} "
            "AND (f.scope = 'national' OR (f.scope = 'state' AND f.state_id = d.state_id))))"
        ),
        "festival_lag_7d": (
            "(EXISTS (SELECT 1 FROM features.festival_calendar f "
            f"WHERE f.fest_date BETWEEN d.arrival_date - {spec.FESTIVAL_EDGE_DAYS} AND d.arrival_date "
            "AND (f.scope = 'national' OR (f.scope = 'state' AND f.state_id = d.state_id))))"
        ),
    }


def _dormant_exprs() -> dict:
    return {
        "rh_mean_pct": "NULL::double precision",
        "rain_growing_mm": "NULL::double precision",
        "rain_harvest_mm": "NULL::double precision",
        "extreme_rain_flag": "NULL::boolean",
        "extreme_heat_flag": "NULL::boolean",
        "mandi_type": "NULL::text",
    }


def _feature_exprs() -> dict:
    # derived features are computed inside the `derived` CTE (over `rolled r`);
    # at this level every feature is read from `d` (the derived row).
    exprs = {n: f"d.{n}" for n in spec.feature_columns()}
    exprs.update(_seasonal_exprs())
    exprs.update(_dormant_exprs())
    exprs.update({
        "completeness_90d": "d.obs_count_90d::double precision / 90.0",
        "obs_density_30d": "d.obs_count_30d::double precision / 30.0",
        "region_cluster": (
            "(SELECT (floor(m.latitude / 2) * 100 + floor(m.longitude / 2))::smallint "
            "FROM public.mandi_master m WHERE m.mandi_id = d.mandi_id)"
        ),
    })
    missing = [c for c in spec.feature_columns() if c not in exprs]
    if missing:
        raise ValueError(f"no SQL expression for features: {missing}")
    return exprs


def _compose_chunk_sql() -> str:
    cols = spec.feature_columns()
    exprs = _feature_exprs()
    select_list = ",\n       ".join(f"{exprs[c]} AS {c}" for c in cols)
    conflict_set = ",\n  ".join(f"{c} = EXCLUDED.{c}" for c in cols)
    rolled_list = ",\n    ".join(_rolled_exprs())
    return f"""WITH win AS (
  SELECT s.mandi_id, s.district_id, s.state_id, s.day_value, s.arrival_date,
         {', '.join(_win_exprs())}
  FROM chunk_src s
  {_LAG_JOINS}
  LEFT JOIN chunk_signals x ON x.mandi_id = s.mandi_id
                           AND x.day_value = s.day_value
  WINDOW {_WINDOWS}
),
rolled AS (
  SELECT w.mandi_id, w.district_id, w.state_id, w.day_value, w.arrival_date,
         {rolled_list}
  FROM win w
  LEFT JOIN (SELECT a.state_id, a.day_value,
                    count(DISTINCT b.mandi_id) AS n_rep
             FROM (SELECT DISTINCT state_id, day_value, mandi_id FROM chunk_src) a
             JOIN (SELECT DISTINCT state_id, day_value, mandi_id FROM chunk_src) b
               ON b.state_id = a.state_id
              AND b.day_value BETWEEN a.day_value - 7 AND a.day_value - 1
             GROUP BY a.state_id, a.day_value) mr
    ON mr.state_id = w.state_id AND mr.day_value = w.day_value
),
derived AS (
  SELECT r.*, n.nbr_price_mean_7d, n.nbr_price_mean_30d, n.nbr_obs_count_7d,
         {' , '.join(f'{e} AS {n}' for n, e in _derived_exprs().items())}
  FROM rolled r
  LEFT JOIN (SELECT chunk_mandi, day_value,
                    sum(s) OVER wn7 / NULLIF(sum(c) OVER wn7, 0) AS nbr_price_mean_7d,
                    sum(c) OVER wn7 AS nbr_obs_count_7d,
                    sum(s) OVER wn30 / NULLIF(sum(c) OVER wn30, 0) AS nbr_price_mean_30d
             FROM nbr_daily
             WINDOW wn7 AS (PARTITION BY chunk_mandi ORDER BY day_value
                            RANGE BETWEEN 7 PRECEDING AND 1 PRECEDING),
                    wn30 AS (PARTITION BY chunk_mandi ORDER BY day_value
                             RANGE BETWEEN 30 PRECEDING AND 1 PRECEDING)
            ) n
    ON n.chunk_mandi = r.mandi_id AND n.day_value = r.day_value
  LEFT JOIN LATERAL (
      SELECT m.msp_inr_qtl
      FROM market_intel.msp_series m
      JOIN public.commodity_master cm ON cm.commodity_id = %(cid)s
      WHERE lower(cm.commodity_name) = lower(m.commodity)
        AND m.effective_from <= r.arrival_date
        AND r.arrival_date <= m.effective_to
      ORDER BY m.effective_from DESC
      LIMIT 1
  ) msp ON true
)
INSERT INTO features.price_features (
  commodity_id, state_id, district_id, mandi_id, price_date,
  feature_version, generated_at,
  {', '.join(cols)}
)
SELECT %(cid)s, d.state_id, d.district_id, d.mandi_id, d.arrival_date,
       %(version)s, now(),
       {select_list}
FROM derived d
WHERE d.day_value BETWEEN %(start_dv)s AND %(end_dv)s
ON CONFLICT (commodity_id, state_id, district_id, mandi_id, price_date) DO UPDATE SET
  feature_version = EXCLUDED.feature_version,
  generated_at = now(),
  {conflict_set}"""


def _crop_params(conn, commodity_id: int, state_id: int) -> dict:
    rows = conn.execute(
        """SELECT state_id, sowing_months, harvest_months, marketing_months,
                  peak_months
           FROM features.crop_calendar WHERE commodity_id = %s""",
        (commodity_id,),
    ).fetchall()
    state_rows = [r for r in rows if r[0] == state_id]
    picked = state_rows if state_rows else [r for r in rows if r[0] is None]
    if not picked:
        return {"sowing": [], "harvest": [], "marketing": [], "peak": [],
                "crop_known": False}
    return {
        "sowing": [m for r in picked for m in r[1]],
        "harvest": [m for r in picked for m in r[2]],
        "marketing": [m for r in picked for m in r[3]],
        "peak": [m for r in picked for m in r[4]],
        "crop_known": True,
    }


def _day_value(d) -> int:
    if isinstance(d, str):
        d = dt.date.fromisoformat(d)
    return (d - dt.date(1970, 1, 1)).days


def _missingness(conn, version, date_start, date_end, commodity_ids, state_ids):
    """Per-column null fractions for the rows this run covers (one scan)."""
    cols = spec.feature_columns()
    where = ["feature_version = %s"]
    args = [version]
    if date_start:
        where.append("price_date >= %s")
        args.append(date_start)
    if date_end:
        where.append("price_date <= %s")
        args.append(date_end)
    where.append("commodity_id = ANY(%s::int[])")
    args.append(commodity_ids)
    where.append("state_id = ANY(%s::int[])")
    args.append(state_ids)
    aggs = ", ".join(f"count(*) FILTER (WHERE {c} IS NULL) AS {c}" for c in cols)
    row = conn.execute(
        f"SELECT count(*)::bigint, min(price_date), max(price_date), {aggs} "
        f"FROM features.price_features WHERE {' AND '.join(where)}",
        args,
    ).fetchone()
    rows = int(row[0])
    date_min = row[1].isoformat() if row[1] else None
    date_max = row[2].isoformat() if row[2] else None
    if rows == 0:
        return {"rows": 0, "date_min": date_min, "date_max": date_max,
                "by_group": {}, "all_null": [], "null_fraction": {}}
    nulls = dict(zip(cols, row[3:]))
    frac = {c: round(n / rows, 4) for c, n in nulls.items()}
    grouped = {}
    for f in spec.FEATURE_SPECS:
        grouped.setdefault(f["group"], []).append(frac[f["name"]])
    return {
        "rows": rows,
        "date_min": date_min,
        "date_max": date_max,
        "by_group": {
            g: {"columns": len(v),
                "mean_null_fraction": round(sum(v) / len(v), 4)}
            for g, v in grouped.items()
        },
        "all_null": sorted(c for c, n in nulls.items() if n == rows),
        "null_fraction": frac,
    }


def _merge_gate_report(agg: dict, chunk_report: dict) -> None:
    """Fold one chunk's gate report into the run-level per-block report."""
    for block, br in chunk_report["blocks"].items():
        cur = agg.get(block)
        if cur is None:
            merged = {
                "features": list(br["features"]),
                "origins_checked": br["origins_checked"],
                "max_source_date": br["max_source_date"],
            }
            if br.get("seeded"):
                merged["seeded"] = True
            agg[block] = merged
            continue
        if br.get("seeded"):
            continue
        cur["origins_checked"] = ((cur["origins_checked"] or 0)
                                  + (br["origins_checked"] or 0))
        if br["max_source_date"] is not None and (
                cur["max_source_date"] is None
                or br["max_source_date"] > cur["max_source_date"]):
            cur["max_source_date"] = br["max_source_date"]


def build(conn, commodities=None, states=None, start_date=None, end_date=None,
          version: str = spec.FEATURE_VERSION, refresh_neighbours=None,
          log=None) -> dict:
    """Build feature rows for the requested scope. Idempotent (upsert)."""
    log = log or (lambda msg: print(msg, flush=True))
    n_features = spec.validate_specs()
    ensure_schema(conn)
    commodity_ids, state_ids = _resolve_scope(conn, commodities, states)
    seed_stats = calendar_seed.ensure_all(conn, refresh_neighbours=refresh_neighbours)
    _assert_scope_clean(conn, commodity_ids, state_ids)

    params = {
        "commodities": commodity_ids,
        "states": state_ids,
        "start_dv": _day_value(start_date) if start_date else -10**6,
        "end_dv": _day_value(end_date) if end_date else 10**6,
        "version": version,
    }
    run_id = conn.execute(
        """INSERT INTO features.feature_runs
             (feature_version, feature_count, params, notes)
           VALUES (%s, %s, %s::jsonb, %s) RETURNING run_id""",
        (version, n_features,
         json.dumps({k: (v if isinstance(v, (int, str, list, bool, type(None)))
                         else str(v)) for k, v in params.items()}),
         f"build scope: commodities={commodities!r} states={states!r} "
         f"dates=[{start_date}..{end_date}] version={version}"),
    ).fetchone()[0]

    chunk_sql = _compose_chunk_sql()
    conn.execute(_TEMP_TABLES)
    metadata.write_metadata_for_run(conn, run_id, version)
    chunks = _chunks(conn, commodity_ids, state_ids)
    log(f"feature build run {run_id}: {n_features} features, "
        f"{len(chunks)} commodity+state chunks, seeds {seed_stats}")

    rows_written = 0
    gate_blocks = {}
    t0 = time.monotonic()
    for i, (cid, sid) in enumerate(chunks, 1):
        chunk_params = {
            "cid": cid, "sid": sid,
            "wlag": SOURCE_LAG, "flag": SOURCE_LAG,
            **params, **_crop_params(conn, cid, sid),
        }
        conn.execute(
            """TRUNCATE chunk_src;
               TRUNCATE nbr_src; TRUNCATE nbr_daily; TRUNCATE gap_src;
               TRUNCATE chunk_signals; TRUNCATE chunk_prov;""")
        # attribute passthrough (variety/grade/ingested_at) from raw
        # mandi_prices via the same fpi_norm resolution Phase 1 used
        conn.execute(_RAW_ATTRS_LOAD, chunk_params)
        # gap ledger (read-only): past gap ends for this commodity's series
        conn.execute(_GAP_SRC_LOAD, chunk_params)
        # prices/keys from the Phase 1 aggregates (duplicates already
        # resolved there as the median of the day's rows)
        conn.execute(_CHUNK_SRC_LOAD, chunk_params)
        # neighbour source: the whole commodity across states (neighbours
        # ignore state borders)
        conn.execute(_NBR_SRC_LOAD, chunk_params)
        conn.execute(
            """INSERT INTO nbr_daily (chunk_mandi, day_value, s, c)
               SELECT n.mandi_id, s.day_value, sum(s.modal_price), count(*)
               FROM nbr_src s
               JOIN features.mandi_neighbours n ON n.neighbour_id = s.mandi_id
               GROUP BY n.mandi_id, s.day_value""",
        )
        # weather/futures signals at obs_date/trade_date <= T - SOURCE_LAG
        conn.execute(_SIGNALS_LOAD, chunk_params)
        # one transaction per chunk: the leakage gate runs before commit so
        # a violation leaves no leaky feature rows behind
        conn.execute("BEGIN")
        try:
            cur = conn.execute(chunk_sql, chunk_params)
            rows_written += cur.rowcount
            conn.execute(_PROV_LOAD)
            _merge_gate_report(
                gate_blocks,
                gate.run_leakage_gate(conn,
                                      {"commodity_id": cid, "state_id": sid}))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        if i % 25 == 0 or i == len(chunks):
            log(f"  chunk {i}/{len(chunks)} rows={rows_written} "
                f"elapsed={time.monotonic() - t0:.0f}s")

    missingness = _missingness(conn, version, start_date, end_date,
                               commodity_ids, state_ids)
    date_min = missingness.pop("date_min") or (
        start_date.isoformat() if isinstance(start_date, dt.date) else start_date)
    date_max = missingness.pop("date_max") or (
        end_date.isoformat() if isinstance(end_date, dt.date) else end_date)
    gate_report = {"blocks": gate_blocks, "violations": 0}
    conn.execute(
        """UPDATE features.feature_runs
           SET finished_at = now(), rows_written = %s, chunk_count = %s,
               date_start = %s, date_end = %s, missingness = %s::jsonb,
               params = params || %s::jsonb
           WHERE run_id = %s""",
        (rows_written, len(chunks), date_min, date_max,
         json.dumps(missingness),
         json.dumps({"leakage_gate": gate_report}), run_id),
    )
    summary = {"run_id": run_id, "chunks": len(chunks), "rows_written": rows_written,
               "feature_version": version, "feature_count": n_features,
               "date_start": date_min, "date_end": date_max,
               "all_null_columns": len(missingness["all_null"]),
               "leakage_gate_blocks": sorted(gate_blocks),
               "elapsed_s": round(time.monotonic() - t0, 1)}
    log(f"feature build done: {summary}")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--commodities", nargs="*")
    ap.add_argument("--states", nargs="*")
    ap.add_argument("--start-date")
    ap.add_argument("--end-date")
    ap.add_argument("--version", default=spec.FEATURE_VERSION)
    ap.add_argument("--refresh-neighbours", action="store_true")
    args = ap.parse_args()
    from app import config  # noqa: PLC0415 — CLI only
    from app.db import connect  # noqa: PLC0415

    with connect() as conn:
        summary = build(conn, commodities=args.commodities, states=args.states,
                        start_date=args.start_date, end_date=args.end_date,
                        version=args.version,
                        refresh_neighbours=True if args.refresh_neighbours else None)
    print(summary)


if __name__ == "__main__":
    main()
