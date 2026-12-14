"""Crop-view (FPI-002 phase C): location-aware price + forecast per commodity.

Reads market_intel.mandi_prices for today's rates, price_forecasts for the horizon rows
(stored by run_daily at FPI_HORIZON_DAYS), model_selection + horizon_selection
for confidence labels, and mandi_geo for distance/net realisation. Reuses the
evidence-quality filter spirit of recommend.py (lookback, min reporting days)
so the two views never disagree about which mandis are reportable.

Confidence labels come ONLY from real backtest data (ticket §3.4):
    <=5% high, 5-8% medium, 8-12% low, >12% gated, no backtest -> not yet
    measured. Horizons > 14d are always "not yet measured" (MAX_HORIZON of
    the backtest in scripts/backtest_horizons.py is 14).
"""
import datetime as dt

from app.forecasting import engine
from app.recommend import _haversine_km

LOOKBACK_DAYS = 30
# Same adaptive evidence filter as recommend.py: need MIN_REPORTING_DAYS
# distinct days, but relax when the whole market reported fewer days.
MIN_REPORTING_DAYS = 2
STALE_DAYS = 7          # mandate staleness (AGENTS.md rule 2)

_LABEL_BANDS = ((0.05, "high"), (0.08, "medium"), (0.12, "low"))


def confidence_label(days: int, mape: float | None) -> dict:
    """Label from the per-horizon backtest only; nothing invented."""
    if days > 14 or mape is None:
        return {"label": "not yet measured", "mape_pct": None, "basis": "backtest"}
    for cap, label in _LABEL_BANDS:
        if mape <= cap:
            return {"label": label, "mape_pct": round(mape * 100, 1),
                    "basis": "backtest"}
    return {"label": "gated", "mape_pct": round(mape * 100, 1), "basis": "backtest"}


def _selection_latest(conn, commodity: str, origin: dict | None,
                      state: str | None, district: str | None,
                      radius_km: int) -> dt.date | None:
    """Latest arrival inside the selection's scope, ignoring the 30-day
    lookback — so an empty view can say *why* it is empty, and since when."""
    params = {"commodity": commodity}
    if origin:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT market_name AS mandi, max(arrival_date)
                     FROM market_intel.mandi_prices
                    WHERE commodity_name = %(commodity)s
                    GROUP BY market_name""", params)
            rows = cur.fetchall()
            cur.execute("SELECT mandi, lat, lon FROM mandi_geo")
            geo = {m: (float(la), float(lo)) for m, la, lo in cur.fetchall()
                   if la is not None and lo is not None}
        latest = None
        for mandi, arr in rows:
            g = geo.get(mandi)
            if arr is None or g is None:
                continue
            if _haversine_km(origin["lat"], origin["lon"], g[0], g[1]) <= radius_km:
                latest = arr if latest is None or arr > latest else latest
        return latest
    where = "commodity_name = %(commodity)s"
    if state:
        where += " AND state_name = %(state)s"
        params["state"] = state
    if district:
        where += " AND district_name = %(district)s"
        params["district"] = district
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT max(arrival_date) FROM market_intel.mandi_prices "
            f"WHERE {where}", params)
        return cur.fetchone()[0]


def _empty_selection_notice(commodity: str, scope_label: str,
                            sel_latest: dt.date | None,
                            as_of: dt.date) -> str:
    """Truthful explanation for an empty crop view; never hides the gap."""
    if sel_latest is None:
        return (f"No {commodity} arrivals found for {scope_label} in the "
                f"database — the source feed has never reported this "
                f"commodity here (or no mandi in range is geo-located).")
    if (as_of - sel_latest).days >= LOOKBACK_DAYS:
        return (f"No reportable mandis for {scope_label}: the source feed has "
                f"not reported {commodity} here since {sel_latest.isoformat()} "
                f"({(as_of - sel_latest).days} days before the freshest data, "
                f"{as_of.isoformat()}, from other markets) — a reporting gap, "
                f"not necessarily an empty market.")
    return (f"No reportable mandis for {scope_label}: arrivals exist through "
            f"{sel_latest.isoformat()}, but no mandi has geo coordinates, "
            f"enough recent reporting days, and a forecast passing the "
            f"{engine.GATE_MAPE:.0%} held-out accuracy gate.")


def _resolve_origin(conn, lat: float | None, lon: float | None,
                    mandi: str | None) -> tuple[dict | None, list[str]]:
    """Origin (lat+lon wins over mandi name) or None; unmatched names back."""
    if lat is not None and lon is not None:
        return {"lat": lat, "lon": lon, "mandi": None}, []
    if mandi:
        with conn.cursor() as cur:
            cur.execute("SELECT lat, lon FROM mandi_geo WHERE mandi = %s LIMIT 1",
                        (mandi,))
            row = cur.fetchone()
        if row:
            return {"lat": float(row[0]), "lon": float(row[1]), "mandi": mandi}, []
        return None, [mandi]
    return None, []


def _nearby_mandis(conn, commodity: str, as_of: dt.date, origin: dict | None,
                   state: str | None, district: str | None,
                   radius_km: int) -> list[dict]:
    """Reportable mandis for the commodity, ranked.

    With an origin: geo-matched mandis within radius_km, nearest first.
    Without: state/district-filtered, ranked on cleaned median modal price
    (same lookback / min-reporting-days filter spirit as recommend.py)."""
    params = {"commodity": commodity, "as_of": as_of}
    geo_join = ""
    dist_col = ""
    order = "r.modal_price DESC"
    if origin:
        # haversine runs in Python (recommend._haversine_km): the join only
        # brings lat/lon in; the radius filter is applied below on rows.
        geo_join = "JOIN mandi_geo g ON g.mandi = r.mandi"
        dist_col = ", g.lat AS g_lat, g.lon AS g_lon"
        order = "r.mandi"
    else:
        geo_join = " WHERE true"
        if state:
            geo_join += " AND r.state = %(state)s"
            params["state"] = state
        if district:
            geo_join += " AND r.district = %(district)s"
            params["district"] = district
    with conn.cursor() as cur:
        cur.execute(
            f"""
            WITH recent AS (
                SELECT market_name AS mandi, max(state_name) AS state,
                       max(district_name) AS district,
                       percentile_cont(0.5) WITHIN GROUP
                           (ORDER BY modal_price) AS modal_price,
                       min(min_price) AS min_price, max(max_price) AS max_price,
                       max(arrival_date) AS arrival_date,
                       count(DISTINCT arrival_date) AS days_reported
                FROM market_intel.mandi_prices
                WHERE commodity_name = %(commodity)s
                  AND arrival_date > %(as_of)s - {LOOKBACK_DAYS}
                  AND arrival_date <= %(as_of)s AND modal_price > 0
                GROUP BY market_name
                HAVING count(DISTINCT arrival_date)
                       >= least({MIN_REPORTING_DAYS},
                                (SELECT count(DISTINCT arrival_date)
                                   FROM market_intel.mandi_prices
                                 WHERE commodity_name = %(commodity)s
                                   AND arrival_date > %(as_of)s - {LOOKBACK_DAYS}
                                   AND arrival_date <= %(as_of)s AND modal_price > 0))
            )
            SELECT r.mandi, r.state, r.district, r.modal_price, r.min_price,
                   r.max_price, r.arrival_date, r.days_reported{dist_col}
            FROM recent r {geo_join}
            ORDER BY {order}, r.mandi
            LIMIT 200
            """,
            params,
        )
        rows = cur.fetchall()
    from app.recommend import _haversine_km
    out = []
    for row in rows:
        m, s, d, mp, mn, mx, a, dr = row[:8]
        e = {"mandi": m, "state": s, "district": d,
             "modal_price": mp, "min_price": mn, "max_price": mx,
             "arrival_date": a, "days_reported": dr, "distance_km": None}
        if origin and len(row) > 8 and row[8] is not None:
            dist = _haversine_km(origin["lat"], origin["lon"],
                                 float(row[8]), float(row[9]))
            if dist <= radius_km:
                e["distance_km"] = round(dist, 1)
            else:
                continue
        out.append(e)
    if origin:
        out.sort(key=lambda e: (e["distance_km"] is None, e["distance_km"] or 0,
                                e["mandi"]))
    # Candidates only: the forecast gate is applied by the caller, which then
    # caps what it serves. Truncating here dropped every reportable mandi of a
    # state whenever they ranked below the cap on price (2026-12-13: 0 nearby
    # for Onion/Tamil Nadu although reportable pairs existed).
    return out


def _forecast_block(conn, commodity: str, mandi: str, as_of: dt.date,
                    days: int) -> dict:
    """Stored forecast rows sliced to `days`, + backtest confidence."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT forecast_for_date, forecast_price, ci_low, ci_high
               FROM price_forecasts
               WHERE commodity = %s AND mandi = %s
                 AND forecast_for_date > %s
                 AND generated_at = (SELECT max(generated_at) FROM price_forecasts
                                     WHERE commodity = %s AND mandi = %s)
               ORDER BY forecast_for_date LIMIT %s""",
            (commodity, mandi, as_of, commodity, mandi, days),
        )
        rows = cur.fetchall()
        # Latest overall gate from model_selection (authoritative gate), plus
        # the per-horizon bucket MAPE for the requested horizon.
        # FPI-003: the gate reads the HELD-OUT MAPE (final fold, never used
        # for selection), not the selection-fold `mape`, which is optimistic.
        cur.execute("SELECT holdout_mape FROM model_selection "
                    "WHERE commodity = %s AND mandi = %s",
                    (commodity, mandi))
        sel = cur.fetchone()
        bucket = ("1-3" if days <= 3 else "4-7" if days <= 7
                  else "8-14" if days <= 14 else None)
        bucket_mape = None
        if bucket:
            cur.execute("SELECT mape FROM horizon_selection "
                        "WHERE commodity = %s AND mandi = %s AND horizon_bucket = %s",
                        (commodity, mandi, bucket))
            r = cur.fetchone()
            bucket_mape = float(r[0]) if r else None
    gate_mape = float(sel[0]) if sel and sel[0] is not None else None
    # Fail closed: no held-out score (untested pair, or the chosen model
    # could not be scored on the held-out fold) hides the forecast too.
    is_gated = gate_mape is None or gate_mape > engine.GATE_MAPE
    shown = bool(rows) and not is_gated
    if not rows:
        hidden_reason = "no forecast stored for this pair/horizon"
    elif is_gated and gate_mape is None:
        hidden_reason = "no held-out backtest score for this pair"
    elif is_gated:
        hidden_reason = (f"held-out backtest MAPE {gate_mape:.1%} above "
                         f"{engine.GATE_MAPE:.0%} gate")
    else:
        hidden_reason = None
    if is_gated:
        conf = {"label": "gated",
                "mape_pct": None if gate_mape is None else round(gate_mape * 100, 1),
                "basis": "backtest"}
    elif days > 14 or bucket_mape is None:
        conf = {"label": "not yet measured", "mape_pct": None, "basis": "backtest"}
    else:
        for cap, label in _LABEL_BANDS:
            if bucket_mape <= cap:
                conf = {"label": label, "mape_pct": round(bucket_mape * 100, 1),
                        "basis": "backtest"}
                break
        else:
            conf = {"label": "low", "mape_pct": round(bucket_mape * 100, 1),
                    "basis": "backtest"}
    return {
        "rows": [{"date": d.isoformat(), "price": float(p),
                  "ci_low": lo and float(lo), "ci_high": hi and float(hi)}
                 for d, p, lo, hi in rows],
        "horizon_days": days,
        "confidence": conf,
        "shown": shown,
        "hidden_reason": hidden_reason,
    }


def crop_view(conn, commodity: str, days: int = 7,
              lat: float | None = None, lon: float | None = None,
              mandi: str | None = None, state: str | None = None,
              district: str | None = None, radius_km: int = 100,
              transport_rate: float = 1.0) -> dict:
    from fastapi import HTTPException

    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices "
                    "WHERE commodity_name = %s", (commodity,))
        as_of = cur.fetchone()[0]
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    if as_of is None:
        raise HTTPException(
            404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
    if as_of is None:
        return {"commodity": commodity, "as_of": None, "days_requested": days,
                "origin": None, "radius_km": None, "nearby": [], "no_data": [],
                "gated": [], "data_currency": {"latest_arrival": None,
                                               "stale": True, "generated_at": now}}
    origin, unmatched = _resolve_origin(conn, lat, lon, mandi)
    use_origin = origin is not None
    cands = _nearby_mandis(conn, commodity, as_of, origin if use_origin else None,
                           state, district, radius_km)
    # Staleness is judged on the selection's own latest arrival, not the
    # commodity's global max — a state the feed stopped covering must not
    # inherit freshness from other markets (AGENTS.md rule 2).
    sel_latest = _selection_latest(conn, commodity, origin if use_origin else None,
                                   state, district, radius_km)
    scope_label = (f"{radius_km} km of {origin.get('mandi') or 'your location'}"
                   if use_origin else
                   f"{district} ({state})" if district and state else
                   state or district or "this selection")
    sel_days_behind = ((dt.date.today() - sel_latest).days
                       if sel_latest else None)
    gated, nearby = [], []
    for c in cands:
        days_behind = (as_of - c["arrival_date"]).days
        fb = _forecast_block(conn, commodity, c["mandi"], as_of, days)
        if fb["confidence"]["label"] == "gated":
            gated.append({"mandi": c["mandi"], "reason": fb["hidden_reason"]})
            continue
        rate = {"modal_price": float(c["modal_price"]),
                "min_price": float(c["min_price"]),
                "max_price": float(c["max_price"]),
                "arrival_date": c["arrival_date"].isoformat(),
                "stale": days_behind > STALE_DAYS, "days_behind": days_behind}
        entry = {"mandi": c["mandi"], "state": c["state"],
                 "district": c["district"], "rate": rate, "forecast": fb}
        if use_origin:
            dist = c["distance_km"]
            if dist is not None:
                transport = round(dist * transport_rate, 2)
                entry["distance_km"] = dist
                entry["transport_cost"] = transport
                entry["net_price"] = round(rate["modal_price"] - transport, 2)
            else:
                entry["distance_km"] = entry["transport_cost"] = None
                entry["net_price"] = None
        nearby.append(entry)
    if use_origin:
        nearby.sort(key=lambda e: (e["net_price"] is None, -(e["net_price"] or 0)))
    # Cap what is served (low-bandwidth payload), not what is checked above:
    # rank after the cap so rank 1 is the best served mandi.
    nearby = nearby[:25]
    gated = gated[:25]
    for i, e in enumerate(nearby):
        e["rank"] = i + 1
    result = {
        "commodity": commodity,
        "as_of": as_of.isoformat(),
        "days_requested": days,
        "origin": origin,
        "radius_km": radius_km if use_origin else None,
        "nearby": nearby,
        "no_data": [{"mandi": m, "reason": "mandi name not geo-matched"}
                    for m in unmatched],
        "gated": gated,
        "data_currency": {"latest_arrival": sel_latest.isoformat()
                          if sel_latest else None,
                          "stale": sel_latest is None
                          or sel_days_behind > STALE_DAYS,
                          "days_behind": sel_days_behind,
                          "commodity_latest_arrival": as_of.isoformat(),
                          "generated_at": now},
    }
    if not nearby:
        # Never a bare "no reportable mandis": say when the feed last
        # reported this commodity in scope, and what else was checked.
        result["notice"] = _empty_selection_notice(
            commodity, scope_label, sel_latest, as_of)
    return result
