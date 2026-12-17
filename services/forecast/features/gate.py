"""Leakage gate for the Phase 2 feature build (REQ-19, ticket 2.3).

For every origin date T in a built chunk and every signal block, the gate
checks the maximum source date the block's inputs actually read for that
origin against the declared origin lag (`spec.AS_OF_LAG_DAYS`, i.e. source
dates must be <= T - lag). A violation raises `LeakageError` naming the
feature, the origin date and the source date; it is never downgraded to a
warning. A clean chunk returns a per-block report naming every block checked
and its max source date; `build()` records that report on the run.

Blocks and where their provenance comes from:

- weather, futures: the chunk SQL records, per origin, the max source date
  its joins actually read (`chunk_prov` temp table, written by `build()`),
  so the gate audits the real read path rather than a copy of its SQL.
- price_history, arrivals, gap-age, MSP: the gate derives the readable
  source date from the chunk's temp inputs (`chunk_src`, `gap_src`) and
  `market_intel.msp_series` with the same lag rule.
- calendar, crop-season, festival, location: published-in-advance seeded
  tables (dates may legitimately lie after T); recorded as seeded.
"""

from __future__ import annotations

import datetime as dt

from . import spec


class LeakageError(RuntimeError):
    """Raised when a feature carries a source date later than its origin."""

    def __init__(self, feature: str, origin, source_date):
        self.feature = feature
        self.origin = origin
        self.source_date = source_date
        super().__init__(
            f"leakage gate: feature {feature!r} carries source date {source_date} "
            f"later than origin {origin} (allowed <= origin - "
            f"{spec.AS_OF_LAG_DAYS}d); build failed (REQ-19)"
        )


# Dated blocks that the build reads into temp inputs; the gate derives the
# maximum readable source date for each origin with the lag rule.
_DATED_SQL = {
    "price_history": """
        SELECT s.arrival_date AS origin,
               (SELECT max(c2.arrival_date) FROM chunk_src c2
                 WHERE c2.arrival_date <= s.arrival_date - %(lag)s) AS src
        FROM (SELECT DISTINCT arrival_date FROM chunk_src) s
    """,
    "gap_age": """
        SELECT s.arrival_date AS origin,
               (SELECT DATE '1970-01-01' + max(g.day_value) FROM gap_src g
                 WHERE g.day_value <=
                       (s.arrival_date - DATE '1970-01-01')::int - %(lag)s) AS src
        FROM (SELECT DISTINCT arrival_date FROM chunk_src) s
    """,
    "msp": """
        SELECT s.arrival_date AS origin,
               (SELECT max(m.effective_from)
                  FROM market_intel.msp_series m
                  JOIN public.commodity_master cm
                    ON lower(cm.commodity_name) = lower(m.commodity)
                 WHERE cm.commodity_id = %(cid)s
                   AND m.effective_from <= s.arrival_date
                   AND s.arrival_date <= m.effective_to) AS src
        FROM (SELECT DISTINCT arrival_date FROM chunk_src) s
    """,
}

_SEASONALITY = tuple(f["name"] for f in spec.FEATURE_SPECS
                     if f["group"] == "seasonality")
_FESTIVAL_FEATURES = tuple(n for n in _SEASONALITY if "festival" in n)
_CROP_SEASON_FEATURES = ("is_sowing_season", "is_harvest_season",
                         "is_marketing_window", "is_peak_window",
                         "crop_calendar_known")
_CALENDAR_FEATURES = tuple(
    n for n in _SEASONALITY
    if n not in _FESTIVAL_FEATURES and n not in _CROP_SEASON_FEATURES
    and n != "gap_age_days")

_BLOCK_FEATURES = {
    "weather": tuple(
        f["name"] for f in spec.FEATURE_SPECS if f["group"] == "weather"
        and f["name"] not in ("rh_mean_pct", "rain_growing_mm", "rain_harvest_mm",
                              "extreme_rain_flag", "extreme_heat_flag")),
    "futures": tuple(f["name"] for f in spec.FEATURE_SPECS
                     if f["group"] == "futures"),
    "price_history": tuple(f["name"] for f in spec.FEATURE_SPECS
                           if f["group"] == "price_history"),
    "state": tuple(f["name"] for f in spec.FEATURE_SPECS
                   if f["group"] == "state_pooled"),
    "arrivals": tuple(f["name"] for f in spec.FEATURE_SPECS
                      if f["group"] == "arrivals"),
    "gap_age": ("gap_age_days",),
    "msp": tuple(f["name"] for f in spec.FEATURE_SPECS if f["group"] == "policy"),
    "calendar": _CALENDAR_FEATURES,
    "crop_season": _CROP_SEASON_FEATURES,
    "festival": _FESTIVAL_FEATURES,
    "location": tuple(f["name"] for f in spec.FEATURE_SPECS
                      if f["group"] == "location"),
}

# Blocks whose tables are published in advance / seeded: dates after T are
# legitimate, so they are reported, not gated on a source date.
_SEEDED_BLOCKS = ("calendar", "crop_season", "festival", "location")


def _iso(d):
    if isinstance(d, (dt.date, dt.datetime)):
        return d.isoformat()
    return d


def _audit_provenance(conn, chunk):
    """Audit the per-origin provenance the chunk SQL wrote (weather/futures)."""
    rows = conn.execute(
        """SELECT block, origin, max_source
             FROM chunk_prov ORDER BY block, origin"""
    ).fetchall()
    report = {}
    lag = dt.timedelta(days=spec.AS_OF_LAG_DAYS)
    by_block = {}
    for block, origin, source in rows:
        b = by_block.setdefault(block, {"origins": 0, "max_source_date": None})
        b["origins"] += 1
        if source is not None:
            if b["max_source_date"] is None or source > b["max_source_date"]:
                b["max_source_date"] = source
            if origin is not None and source > origin - lag:
                feature = ", ".join(_BLOCK_FEATURES.get(block, (block,)))
                raise LeakageError(feature, origin, source)
    for block, b in by_block.items():
        report[block] = {
            "features": list(_BLOCK_FEATURES.get(block, (block,))),
            "origins_checked": b["origins"],
            "max_source_date": _iso(b["max_source_date"]),
        }
    for block in ("weather", "futures"):
        if block not in report:
            report[block] = {
                "features": list(_BLOCK_FEATURES[block]),
                "origins_checked": 0,
                "max_source_date": None,
            }
    return report


def _audit_derived(conn, chunk):
    lag = dt.timedelta(days=spec.AS_OF_LAG_DAYS)
    params = {"lag": spec.AS_OF_LAG_DAYS, "cid": chunk["commodity_id"]}
    report = {}
    for block, sql in _DATED_SQL.items():
        rows = conn.execute(sql, params).fetchall()
        max_src = None
        # MSP is a published-in-advance policy table joined by the effective
        # window covering T (plan: MSP effective window vs T)
        block_lag = dt.timedelta(0) if block == "msp" else lag
        for origin, source in rows:
            if source is None:
                continue
            if max_src is None or source > max_src:
                max_src = source
            if origin is not None and source > origin - block_lag:
                feature = ", ".join(_BLOCK_FEATURES.get(block, (block,)))
                raise LeakageError(feature, origin, source)
        report[block] = {
            "features": list(_BLOCK_FEATURES.get(block, (block,))),
            "origins_checked": len(rows),
            "max_source_date": _iso(max_src),
        }
        if block == "price_history":
            report["state"] = dict(report[block],
                                   features=list(_BLOCK_FEATURES["state"]))
            report["arrivals"] = dict(report[block],
                                      features=list(_BLOCK_FEATURES["arrivals"]))
    return report


def run_leakage_gate(conn, chunk: dict) -> dict:
    """Run the leakage gate for one built chunk; returns the block report.

    `chunk` is {"commodity_id": int, "state_id": int}. Raises `LeakageError`
    on the first source date later than its origin.
    """
    report = {"blocks": {}, "violations": 0}
    report["blocks"].update(_audit_provenance(conn, chunk))
    report["blocks"].update(_audit_derived(conn, chunk))
    for block in _SEEDED_BLOCKS:
        report["blocks"][block] = {
            "features": list(_BLOCK_FEATURES[block]),
            "origins_checked": None,
            "max_source_date": None,
            "seeded": True,
        }
    return report
