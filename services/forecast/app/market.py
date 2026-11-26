"""Location-aware market rates for the /forecast page (FPI-004).

Reads mandi_geo for coordinates and mandi_prices for the latest daily rate
per mandi (30-day window). Distance is great-circle
(recommend._haversine_km) from the user's lat/lon.

Honesty rules (AGENTS.md §6.2, ticket §3):
- A mandi with no price data in the window is listed with price: null —
  never a fabricated rate.
- Warnings state exactly what is old, partial or missing.
"""
import datetime as dt
import math

LOOKBACK_DAYS = 30          # rate window: latest daily row inside this span
FRESH_DAYS = 2              # data_freshness bands
STALE_DAYS = 7              # has_recent_data cutoff (crop_view.STALE_DAYS)
DEFAULT_RADIUS_KM = 100


def _nearby_geo(conn, lat: float, lon: float, radius_km: int) -> list[dict]:
    """Geo-matched mandis within radius_km of (lat, lon), nearest first.

    Bounding box prefilter in SQL (cheap even without a spatial index),
    exact haversine in Python — same split as crop_view._nearby_mandis."""
    dlat = radius_km / 111.045
    dlon = radius_km / (111.045 * max(math.cos(math.radians(lat)), 0.01))
    with conn.cursor() as cur:
        cur.execute(
            """SELECT mandi, state, district, lat, lon FROM mandi_geo
               WHERE lat BETWEEN %s AND %s AND lon BETWEEN %s AND %s""",
            (lat - dlat, lat + dlat, lon - dlon, lon + dlon),
        )
        rows = cur.fetchall()
    from app.recommend import _haversine_km

    out = []
    for mandi, state, district, glat, glon in rows:
        if glat is None or glon is None:
            continue
        dist = _haversine_km(lat, lon, float(glat), float(glon))
        if dist <= radius_km:
            out.append({
                "mandi": mandi, "state": state, "district": district,
                "lat": float(glat), "lon": float(glon),
                "distance_km": round(dist, 1),
            })
    out.sort(key=lambda m: (m["distance_km"], m["mandi"]))
    return out


def freshness(days_behind: int | None) -> str:
    if days_behind is None:
        return "no_data"
    if days_behind <= FRESH_DAYS:
        return "fresh"
    if days_behind <= STALE_DAYS:
        return "recent"
    return "stale"


def rates_nearby(conn, commodity: str, lat: float, lon: float,
                 radius_km: int = DEFAULT_RADIUS_KM,
                 max_results: int = 25) -> dict:
    """Latest daily rate per nearby mandi + 7-day change + freshness."""
    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM mandi_prices "
                    "WHERE commodity = %s", (commodity,))
        as_of = cur.fetchone()[0]
    if as_of is None:
        return {"commodity": commodity, "as_of": None, "mandis": [],
                "no_data": True}
    nearby = _nearby_geo(conn, lat, lon, radius_km)
    names = [m["mandi"] for m in nearby]
    prices: dict[str, dict] = {}
    prev: dict[str, object] = {}
    if names:
        with conn.cursor() as cur:
            # Latest row per mandi (index uq_mandi_prices covers
            # commodity+mandi+arrival_date, so this never scans the raw
            # table wider than the commodity's recent window).
            cur.execute(
                """SELECT DISTINCT ON (mandi)
                          mandi, arrival_date, min_price, max_price, modal_price
                   FROM mandi_prices
                   WHERE commodity = %s AND mandi = ANY(%s)
                     AND arrival_date > %s - %s AND arrival_date <= %s
                     AND modal_price > 0
                   ORDER BY mandi, arrival_date DESC""",
                (commodity, names, as_of, LOOKBACK_DAYS, as_of),
            )
            for mandi, a, mn, mx, mp in cur.fetchall():
                prices[mandi] = {"arrival_date": a, "min_price": mn,
                                 "max_price": mx, "modal_price": mp}
            # 7-day change: previous market day in [latest-10, latest-4]
            # (weekly-reporting mandis have no row exactly 7 days earlier).
            cur.execute(
                """SELECT l.mandi, p.modal_price
                   FROM (SELECT DISTINCT ON (mandi) mandi, arrival_date
                         FROM mandi_prices
                         WHERE commodity = %s AND mandi = ANY(%s)
                           AND arrival_date > %s - %s AND arrival_date <= %s
                           AND modal_price > 0
                         ORDER BY mandi, arrival_date DESC) l
                   CROSS JOIN LATERAL
                        (SELECT modal_price FROM mandi_prices p
                         WHERE p.commodity = %s AND p.mandi = l.mandi
                           AND p.arrival_date BETWEEN l.arrival_date - 10
                               AND l.arrival_date - 4 AND p.modal_price > 0
                         ORDER BY p.arrival_date DESC LIMIT 1) p""",
                (commodity, names, as_of, LOOKBACK_DAYS, as_of, commodity),
            )
            prev = dict(cur.fetchall())
    mandis = []
    for g in nearby:
        p = prices.get(g["mandi"])
        entry = {**g, "price": None, "price_change_7d_pct": None,
                 "data_freshness": "no_data", "has_recent_data": False}
        if p:
            days_behind = (as_of - p["arrival_date"]).days
            change = None
            base = prev.get(g["mandi"])
            if base and float(base):
                change = round((float(p["modal_price"]) - float(base))
                               / float(base) * 100, 1)
            entry.update({
                "price": {
                    "arrival_date": p["arrival_date"].isoformat(),
                    "min_price": float(p["min_price"]),
                    "max_price": float(p["max_price"]),
                    "modal_price": float(p["modal_price"]),
                },
                "days_behind": days_behind,
                "price_change_7d_pct": change,
                "data_freshness": freshness(days_behind),
                "has_recent_data": days_behind <= STALE_DAYS,
            })
        mandis.append(entry)
    with_data = [m for m in mandis if m["price"]]
    warnings = []
    if not with_data:
        warnings.append(
            f"No mandi within {radius_km} km has price data for "
            f"{commodity} in the last {LOOKBACK_DAYS} days.")
    else:
        newest = max(m["price"]["arrival_date"] for m in with_data)
        behind = (as_of - dt.date.fromisoformat(newest)).days
        if behind > FRESH_DAYS:
            warnings.append(
                f"Latest price for {commodity} near this location is from "
                f"{newest} ({behind} days old) — rates are not live.")
        empty = len(mandis) - len(with_data)
        if empty:
            warnings.append(
                f"{len(with_data)} of {len(mandis)} nearby mandis have price "
                f"data for {commodity}; the rest are listed without prices.")
    best = None
    if with_data:
        b = max(with_data, key=lambda m: (m["price"]["modal_price"],
                                          -m["distance_km"]))
        best = {"mandi": b["mandi"], "district": b["district"],
                "distance_km": b["distance_km"],
                "modal_price": b["price"]["modal_price"],
                "arrival_date": b["price"]["arrival_date"],
                "data_freshness": b["data_freshness"]}
    return {
        "commodity": commodity,
        "as_of": as_of.isoformat(),
        "origin": {"lat": lat, "lon": lon},
        "radius_km": radius_km,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "mandis": mandis[:max_results],
        "mandis_total": len(mandis),
        "with_data_count": len(with_data),
        "best": best,
        "warnings": warnings,
        "no_data": not with_data,
    }
