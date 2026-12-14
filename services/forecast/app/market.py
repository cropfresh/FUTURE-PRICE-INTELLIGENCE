"""Location-aware market rates for the /forecast page (FPI-004).

Reads mandi_geo for coordinates and market_intel.mandi_prices for the latest daily rate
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
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices "
                    "WHERE commodity_name = %s", (commodity,))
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
            # Latest row per mandi (the canonical store's business key covers
            # market_name+arrival_date, so this never scans the raw table wider
            # than the commodity's recent window).
            cur.execute(
                """SELECT DISTINCT ON (market_name)
                          market_name AS mandi, arrival_date, min_price, max_price,
                          modal_price
                   FROM market_intel.mandi_prices
                   WHERE commodity_name = %s AND market_name = ANY(%s)
                     AND arrival_date > %s - %s AND arrival_date <= %s
                     AND modal_price > 0
                   ORDER BY market_name, arrival_date DESC""",
                (commodity, names, as_of, LOOKBACK_DAYS, as_of),
            )
            for mandi, a, mn, mx, mp in cur.fetchall():
                prices[mandi] = {"arrival_date": a, "min_price": mn,
                                 "max_price": mx, "modal_price": mp}
            # 7-day change: previous market day in [latest-10, latest-4]
            # (weekly-reporting mandis have no row exactly 7 days earlier).
            cur.execute(
                """SELECT l.mandi, p.modal_price
                   FROM (SELECT DISTINCT ON (market_name) market_name AS mandi,
                                arrival_date
                         FROM market_intel.mandi_prices
                         WHERE commodity_name = %s AND market_name = ANY(%s)
                           AND arrival_date > %s - %s AND arrival_date <= %s
                           AND modal_price > 0
                         ORDER BY market_name, arrival_date DESC) l
                   CROSS JOIN LATERAL
                        (SELECT modal_price FROM market_intel.mandi_prices p
                         WHERE p.commodity_name = %s AND p.market_name = l.mandi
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


def _blend(rows_by_date: dict[dt.date, list[tuple[float, float, float]]]) \
        -> list[dict]:
    """Mean forecast price / CI across source mandis per date."""
    out = []
    for day in sorted(rows_by_date):
        vals = rows_by_date[day]
        prices = [v[0] for v in vals]
        lows = [v[1] for v in vals if v[1] is not None]
        highs = [v[2] for v in vals if v[2] is not None]
        out.append({
            "date": day.isoformat(),
            "price": round(sum(prices) / len(prices), 2),
            "ci_low": round(sum(lows) / len(lows), 2) if lows else None,
            "ci_high": round(sum(highs) / len(highs), 2) if highs else None,
            "sources": len(vals),
        })
    return out


def forecast_nearby(conn, commodity: str, lat: float, lon: float,
                    radius_km: int = DEFAULT_RADIUS_KM, days: int = 7) -> dict:
    """Location-aware forecast; scope is stated, never fabricated."""
    from app import crop_view
    from app.forecasting import engine

    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices "
                    "WHERE commodity_name = %s", (commodity,))
        as_of = cur.fetchone()[0]
    if as_of is None:
        return {"commodity": commodity, "as_of": None, "scope": "no_data",
                "forecast": None}
    nearby = _nearby_geo(conn, lat, lon, radius_km)

    # Stored, ungated forecasts among the nearby mandis, nearest first.
    sources, gated = [], []
    no_forecast_count = 0
    for g in nearby:
        fb = crop_view._forecast_block(conn, commodity, g["mandi"], as_of, days)
        if fb["shown"] and fb["rows"]:
            sources.append({**g, "fb": fb})
        elif fb["rows"]:
            gated.append({"mandi": g["mandi"], "reason": fb["hidden_reason"]})
        else:
            no_forecast_count += 1

    block, src_out = None, []
    if sources:
        scope = ("mandi-specific" if len(sources) == 1
                 else "nearby-market-blended")
        rows_by_date: dict[dt.date, list] = {}
        for s in sources:
            for r in s["fb"]["rows"]:
                rows_by_date.setdefault(dt.date.fromisoformat(r["date"]),
                                        []).append(
                    (r["price"], r["ci_low"] and float(r["ci_low"]),
                     r["ci_high"] and float(r["ci_high"])))
        mapes = [s["fb"]["confidence"]["mape_pct"] for s in sources
                 if s["fb"]["confidence"]["mape_pct"] is not None]
        mape = max(mapes) / 100 if mapes else None
        block = {"rows": _blend(rows_by_date), "horizon_days": days,
                 "confidence": crop_view.confidence_label(days, mape)}
        src_out = [{"mandi": s["mandi"], "district": s["district"],
                    "distance_km": s["distance_km"],
                    "mape_pct": s["fb"]["confidence"]["mape_pct"]}
                   for s in sources]
    else:
        # Nothing nearby with a shown forecast: fall back to the district
        # of the nearest geo-matched mandi (any distance), clearly labelled.
        origin_district = nearby[0]["district"] if nearby else None
        origin_state = nearby[0]["state"] if nearby else None
        with conn.cursor() as cur:
            cur.execute(
                """SELECT mandi FROM mandi_geo
                   WHERE state = %s AND district = %s""",
                (origin_state, origin_district),
            )
            district_mandis = [r[0] for r in cur.fetchall()]
        dist_sources = []
        for dm in district_mandis:
            fb = crop_view._forecast_block(conn, commodity, dm, as_of, days)
            if fb["shown"] and fb["rows"]:
                dist_sources.append((dm, fb))
        if dist_sources:
            scope = "district-level"
            rows_by_date = {}
            for dm, fb in dist_sources:
                for r in fb["rows"]:
                    rows_by_date.setdefault(dt.date.fromisoformat(r["date"]),
                                            []).append(
                        (r["price"], r["ci_low"] and float(r["ci_low"]),
                         r["ci_high"] and float(r["ci_high"])))
            mapes = [fb["confidence"]["mape_pct"] for _, fb in dist_sources
                     if fb["confidence"]["mape_pct"] is not None]
            mape = max(mapes) / 100 if mapes else None
            block = {"rows": _blend(rows_by_date), "horizon_days": days,
                     "confidence": crop_view.confidence_label(days, mape)}
            src_out = [{"mandi": dm, "district": origin_district,
                        "distance_km": None,
                        "mape_pct": fb["confidence"]["mape_pct"]}
                       for dm, fb in dist_sources]
        else:
            scope = "no_data"

    warnings = []
    if scope == "no_data":
        if gated:
            warnings.append(
                f"{len(gated)} nearby mandi(s) have stored forecasts but their "
                f"held-out accuracy is above the {engine.GATE_MAPE:.0%} gate, "
                "so none is shown.")
        if no_forecast_count:
            warnings.append(
                f"{no_forecast_count} nearby mandi(s) have no stored forecast "
                f"for {commodity}.")
        warnings.append(
            f"No forecast available for {commodity} within {radius_km} km — "
            "none is invented.")
    elif scope == "nearby-market-blended":
        warnings.append(
            "Forecast is a blend of stored mandi forecasts within "
            f"{radius_km} km — not a forecast for one mandi.")
    elif scope == "district-level":
        warnings.append(
            "No stored forecast within the radius; this is the district-level "
            f"blend ({origin_district} mandis) — wider than your area.")

    return {
        "commodity": commodity,
        "as_of": as_of.isoformat(),
        "origin": {"lat": lat, "lon": lon},
        "radius_km": radius_km,
        "days": days,
        "scope": scope,
        "forecast": block,
        "source_mandis": src_out,
        "gated": gated,
        "warnings": warnings,
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
