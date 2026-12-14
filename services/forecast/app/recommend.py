"""Best-price recommendation engine (phase 4).

For a commodity, compares every market we hold evidence for on the latest
arrival dates — spot mandi prices, 7-day forecast, NCDEX futures and MSP —
and returns a ranked recommendation of where (and whether) to sell.

Evidence cleaning (the ranker trusts a *median*, not one day):
- ranks on the median modal price of the last LOOKBACK_DAYS reporting days,
  requiring MIN_REPORTING_DAYS distinct days;
- drops single-trade rows (min_price = max_price = modal_price), which are
  one trade, not a market signal;
- restricts to the most-traded variety over the last 30 days unless the
  caller picks a variety explicitly, so cotton grades never race each other.

Net realisation: with the customer's origin coordinates the rank is on
modal price minus estimated transport (district-centroid haversine), so
"best" is personal rather than global.

Timing: where the commodity trades on NCDEX, the futures-spot basis powers a
clearly-labelled heuristic hold/sell-now hint.

Only reported (Agmarknet) prices are used; nothing is labelled live.
"""
import datetime as dt
import json
import math

# A forecast is only shown when its backtested MAPE is at most this.
MAPE_SHOW_THRESHOLD = 0.08
# A mandi must have reported on at least this many of the LOOKBACK_DAYS days.
MIN_REPORTING_DAYS = 2
LOOKBACK_DAYS = 3
# Basis (% of spot) above which the heuristic says wait for the futures curve.
BASIS_HOLD_PCT = 2.0

# Commodities traded on NCDEX need a mapping from the Agmarknet name.
FUTURES_MAP = {
    "guarseed": ["GUARSEED10"],
    "guargum": ["GUARGUM5"],
    "castorseed": ["CASTOR"],
    "castor": ["CASTOR"],
    "cotton": ["COTTON"],
    "kapas": ["COTTON"],
    "maize": ["MAIZE"],
    "soybean": ["SOYBEAN"],
    "soyabean": ["SOYBEAN"],
    "rapeseed": ["RMSEED"],
    "mustardseed": ["RMSEED"],
    "jeera": ["JEERAUNJHA", "JEERAMINI"],
    "cuminseed": ["JEERAUNJHA", "JEERAMINI"],
    "turmeric": ["TURMERIC"],
    "chana": ["RAINCHNNAI", "DHANIYA"],
    "gram": ["RAINCHNNAI", "DHANIYA"],
    "blackpepper": ["PEPPER"],
    "pepper": ["PEPPER"],
    "chilli": ["CHILLI"],
    "coriander": ["DHANIYA"],
    "barley": ["BARLEYJPR"],
    "groundnut": ["GROUNDNUT"],
    "sesamum": ["SESAMESEED"],
    "sesame": ["SESAMESEED"],
    "isabgol": ["ISABGOL"],
}

_MSP_MAP = {
    "paddy": "Paddy (Common)",
    "paddy(a)": "Paddy Grade - A",
    "wheat": "Wheat",
    "bajra": "Bajra",
    "maize": "Kharif Maize",
    "jowar": "Jowar (Hybrid)",
    "ragi": "Ragi",
    "tur": "Tur (Arhar)",
    "arhar": "Tur (Arhar)",
    "moong": "Moong",
    "urad": "Urad",
    "groundnut": "Groundnut",
    "sunflower": "Sunflower",
    "soybean": "Soybean",
    "soyabean": "Soybean",
    "sesamum": "Sesamum",
    "nigerseed": "Nigerseed",
    "cotton": "Cotton (Medium Staple)",
    "barley": "Barley",
    "gram": "Gram (Chana)",
    "chana": "Gram (Chana)",
    "masoor": "Masoor (Lentil)",
    "mustard": "Mustard",
    "rapeseed": "Rape Seed",
    "safflower": "Safflower",
    "copra": "Copra",
}


def _msp_for(commodity):
    """Try the full name, then progressively shorter bases: 'Paddy(Common)' -> 'Paddy'."""
    name = commodity.strip().lower()
    candidates = [name]
    stripped = name.replace("(", " ").replace(")", " ")
    parts = [p for p in stripped.replace("-", " ").split() if p]
    if parts and parts[0] not in candidates:
        candidates.append(parts[0])
    joined = "".join(parts)
    if joined not in candidates:
        candidates.append(joined)
    for c in candidates:
        if c in _MSP_MAP:
            return _MSP_MAP[c]
    for p in parts:  # e.g. 'Cummin Seed (Jeera)' -> 'jeera'
        if p in _MSP_MAP:
            return _MSP_MAP[p]
    return None


def _futures_candidates(commodity):
    key = commodity.strip().lower().replace(" ", "").replace("(", "").replace(")", "")
    candidates = [key]
    base = key.split("-")[0]
    if base not in candidates:
        candidates.append(base)
    for c in candidates:
        if c in FUTURES_MAP:
            return FUTURES_MAP[c]
    for word in commodity.strip().lower().replace("(", " ").replace(")", " ").replace("/", " ").split():
        if word in FUTURES_MAP:
            return FUTURES_MAP[word]
    return []


def _haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _choose_variety(cur, commodity, as_of, requested):
    """Pick the variety group to rank. Explicit request wins; otherwise the
    most-traded variety of the last 30 days — unless 'unspecified' dominates,
    in which case all varieties are kept (there is nothing to normalize)."""
    if requested:
        return requested, "requested"
    cur.execute(
        """SELECT coalesce(variety, '(unspecified)') AS v, count(*) AS n
           FROM market_intel.mandi_prices
           WHERE commodity_name = %s AND arrival_date >= %s AND arrival_date <= %s
           GROUP BY 1 ORDER BY n DESC LIMIT 2""",
        (commodity, as_of - dt.timedelta(days=30), as_of),
    )
    rows = cur.fetchall()
    if not rows:
        return None, "none"
    top, n_top = rows[0][0], rows[0][1]
    total = sum(r[1] for r in rows) + (0 if len(rows) < 2 else 0)
    # Full 30-day count for the share denominator.
    cur.execute(
        "SELECT count(*) FROM market_intel.mandi_prices "
        "WHERE commodity_name = %s AND arrival_date >= %s AND arrival_date <= %s",
        (commodity, as_of - dt.timedelta(days=30), as_of),
    )
    total = cur.fetchone()[0]
    if top == "(unspecified)" or n_top < 0.5 * total:
        return None, "all (no dominant variety)"
    return (None if top == "(unspecified)" else top), f"most-traded: {top}"


def recommend(conn, commodity: str, limit: int = 10, origin: tuple | None = None,
              transport_rate: float = 1.0, variety: str | None = None,
              log_it: bool = True, as_of: dt.date | None = None) -> dict:
    cur = conn.cursor()
    evidence = {"spot": True, "forecast": False, "futures": False, "msp": False}

    # 1. Latest arrival date that holds data for this commodity (or the
    #    caller's snapshot date, used to backfill the recommendation log).
    if as_of is None:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices "
                    "WHERE commodity_name = %s", (commodity,))
        as_of = cur.fetchone()[0]
    if as_of is None:
        return {"commodity": commodity, "as_of": None, "recommendations": []}

    variety, variety_reason = _choose_variety(cur, commodity, as_of, variety)

    # 2. Clean evidence: median modal price over the last LOOKBACK_DAYS days,
    #    single-trade rows dropped, mandis need MIN_REPORTING_DAYS days.
    vfilter = " AND coalesce(variety, '') = coalesce(%(variety)s, '')" if variety else ""
    params = {"commodity": commodity, "as_of": as_of, "variety": variety,
              "from30": as_of - dt.timedelta(days=30)}
    cur.execute(
        f"""
        WITH recent AS (
            SELECT market_name AS mandi, state_name AS state, district_name AS district,
                   variety, grade, arrival_date,
                   min_price, max_price, modal_price
            FROM market_intel.mandi_prices
            WHERE commodity_name = %(commodity)s
              AND arrival_date > %(as_of)s - {LOOKBACK_DAYS}
              AND arrival_date <= %(as_of)s
              AND modal_price > 0{vfilter}
        ),
        clean AS (
            SELECT * FROM recent
            WHERE NOT (min_price = max_price AND max_price = modal_price AND
                       -- drop one-trade rows, but only if the mandi also has
                       -- multi-day evidence; a first-time reporter keeps its row
                       (SELECT count(DISTINCT arrival_date) FROM recent r2
                        WHERE r2.mandi = recent.mandi) > 1)
        ),
        per_mandi AS (
            SELECT mandi,
                   max(state) AS state,
                   max(district) AS district,
                   max(variety) AS variety,
                   max(grade) AS grade,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS rank_price,
                   count(DISTINCT arrival_date) AS days_reported,
                   max(arrival_date) AS last_seen
            FROM clean
            GROUP BY mandi
            HAVING count(DISTINCT arrival_date)
                   >= least({MIN_REPORTING_DAYS},
                            (SELECT count(DISTINCT arrival_date) FROM clean))
        ),
        hist AS (
            SELECT market_name AS mandi, avg(modal_price) AS avg_30d
            FROM market_intel.mandi_prices
            WHERE commodity_name = %(commodity)s
              AND arrival_date >= %(from30)s AND arrival_date <= %(as_of)s{vfilter}
            GROUP BY market_name
        )
        SELECT p.mandi, p.state, p.district, p.variety, p.grade,
               p.rank_price, p.days_reported, p.last_seen, h.avg_30d
        FROM per_mandi p LEFT JOIN hist h ON h.mandi = p.mandi
        ORDER BY p.rank_price DESC
        LIMIT %(lim)s
        """,
        {**params, "lim": limit * 4},
    )
    spot_rows = cur.fetchall()
    if not spot_rows:
        return {"commodity": commodity, "as_of": as_of.isoformat(),
                "variety_filter": variety_reason, "recommendations": [],
                "note": "No mandi passed the evidence-quality filter "
                        f"(need {MIN_REPORTING_DAYS} of last {LOOKBACK_DAYS} days, "
                        "non-single-trade rows)."}

    best_rank_price = float(spot_rows[0][5])

    # 3. Backtested 7-day forecast per mandi. Only forecasts whose series'
    #    backtested MAPE is known and under MAPE_SHOW_THRESHOLD are shown.
    forecasts = {}
    if spot_rows:
        cur.execute(
            """
            SELECT DISTINCT ON (mandi) mandi, forecast_price, ci_low, ci_high,
                   model, historical_accuracy, generated_at, stale
            FROM price_forecasts
            WHERE commodity = %s
              AND forecast_for_date = %s + INTERVAL '7 days'
              AND generated_at = (SELECT max(generated_at) FROM price_forecasts
                                  WHERE commodity = %s)
            """,
            (commodity, as_of, commodity),
        )
        for m, fp, lo, hi, model, acc, gen, stale in cur.fetchall():
            usable = acc is not None and 0 < float(acc) <= MAPE_SHOW_THRESHOLD
            forecasts[m] = {
                "forecast_price": fp, "ci_low": lo, "ci_high": hi,
                "model": model, "historical_accuracy": acc,
                "generated_at": gen.isoformat(), "stale": stale,
                "shown": usable,
                "hidden_reason": None if usable else
                    (f"backtested MAPE {float(acc):.1%} above "
                     f"{MAPE_SHOW_THRESHOLD:.0%} threshold" if acc is not None
                     else "no backtested accuracy yet"),
            }
        evidence["forecast"] = any(f["shown"] for f in forecasts.values())

    # 4. Nearest NCDEX contract.
    futures = None
    cands = _futures_candidates(commodity)
    if cands:
        cur.execute(
            """SELECT commodity, contract_expiry, price, trade_date
               FROM futures_prices
               WHERE commodity = ANY(%s) AND contract_expiry >= CURRENT_DATE
               ORDER BY contract_expiry LIMIT 1""",
            (cands,),
        )
        r = cur.fetchone()
        if r:
            futures = {"contract": r[0], "expiry": r[1].isoformat(),
                       "price": r[2], "trade_date": r[3].isoformat()}
            evidence["futures"] = True

    # 5. MSP floor.
    msp = None
    msp_name = _msp_for(commodity)
    if msp_name:
        cur.execute(
            "SELECT msp_inr_qtl, marketing_year FROM msp_prices WHERE commodity = %s",
            (msp_name,),
        )
        r = cur.fetchone()
        if r:
            msp = {"msp_inr_qtl": float(r[0]), "marketing_year": r[1], "applies_to": msp_name}
            evidence["msp"] = True

    # 6. Geocoding for net realisation (only needed when an origin is given).
    geo = {}
    if origin:
        cur.execute("SELECT mandi, lat, lon FROM mandi_geo WHERE mandi = ANY(%s)",
                    ([r[0] for r in spot_rows],))
        geo = {m: (la, lo) for m, la, lo in cur.fetchall()}

    # 7. Build and rank. With an origin, rank on net = price - transport;
    #    otherwise on the cleaned median price.
    recs = []
    for mandi, state, district, v, grade, rank_price, days, last_seen, avg_30d in spot_rows:
        rank_price = float(rank_price)
        vs_best = (rank_price / best_rank_price - 1) * 100
        vs_msp = ((rank_price / msp["msp_inr_qtl"]) - 1) * 100 if msp else None
        rec = {
            "mandi": mandi, "state": state, "district": district,
            "variety": v, "grade": grade,
            "rank_price": round(rank_price, 2),
            "days_reported": days, "last_seen": last_seen.isoformat(),
            "avg_30d": avg_30d and round(float(avg_30d), 2),
            "vs_best_pct": round(vs_best, 2),
            "vs_msp_pct": round(vs_msp, 2) if vs_msp is not None else None,
            "forecast_7d": forecasts.get(mandi),
        }
        if origin:
            g = geo.get(mandi)
            if g:
                dist = _haversine_km(origin[0], origin[1], g[0], g[1])
                transport = round(dist * transport_rate, 2)
                rec["distance_km"] = round(dist, 1)
                rec["transport_cost"] = transport
                rec["net_price"] = round(rank_price - transport, 2)
            else:
                rec["distance_km"] = rec["transport_cost"] = rec["net_price"] = None
                rec["geo"] = "unmatched"
        recs.append(rec)

    if origin and any(r.get("net_price") is not None for r in recs):
        recs.sort(key=lambda r: (r["net_price"] is None, -(r["net_price"] or 0)))
    ranking_basis = "net (price - transport)" if origin and geo else "cleaned median modal price"

    # 8. Timing heuristic from the futures-spot basis.
    timing = None
    if futures and best_rank_price:
        basis = float(futures["price"]) - best_rank_price
        basis_pct = basis / best_rank_price * 100
        if abs(basis_pct) > 50:
            timing = {
                "basis_inr_qtl": round(basis, 2), "basis_pct": round(basis_pct, 2),
                "action": "unavailable",
                "why": ("basis is implausibly wide — the NCDEX quote is probably "
                        "in a different unit or stale; no timing advice given"),
                "note": "Heuristic on reported spot vs NCDEX close, not advice.",
            }
        elif basis_pct >= BASIS_HOLD_PCT:
            action = "hold"
            why = (f"futures premium {basis_pct:+.1f}% over spot suggests waiting "
                   f"until closer to the {futures['expiry']} contract")
        elif basis_pct <= -BASIS_HOLD_PCT:
            action = "sell now"
            why = (f"futures trade {basis_pct:+.1f}% below spot (backwardation): "
                   "the curve expects prices to fall before expiry")
        else:
            action = "neutral"
            why = f"basis {basis_pct:+.1f}% is within the normal band"
        if abs(basis_pct) <= 50:
            timing = {
            "basis_inr_qtl": round(basis, 2), "basis_pct": round(basis_pct, 2),
            "action": action, "why": why,
            "note": "Heuristic on reported spot vs NCDEX close, not advice.",
        }

    # 9. Log the snapshot for next-day hit-rate scoring.
    if log_it and recs:
        cur.executemany(
            """INSERT INTO recommendation_log
                   (commodity, as_of, rank, mandi, rank_price, payload)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (commodity, as_of, mandi) DO UPDATE
                 SET rank = EXCLUDED.rank, rank_price = EXCLUDED.rank_price,
                     payload = EXCLUDED.payload, logged_at = now()""",
            [(commodity, as_of, i + 1, r["mandi"], r["rank_price"],
              json.dumps({"net_price": r.get("net_price"),
                          "distance_km": r.get("distance_km")}))
             for i, r in enumerate(recs[:limit])],
        )

    return {
        "commodity": commodity,
        "as_of": as_of.isoformat(),
        "price_unit": "INR/quintal",
        "variety_filter": variety_reason,
        "ranking_basis": ranking_basis,
        "cleaning": {
            "lookback_days": LOOKBACK_DAYS,
            "min_reporting_days": MIN_REPORTING_DAYS,
            "single_trade_rows_dropped": True,
            "forecast_mape_threshold": MAPE_SHOW_THRESHOLD,
        },
        "note": "Reported mandi prices (Agmarknet), not live or intraday values.",
        "evidence": {
            "markets_compared": len(spot_rows),
            "has_forecast": evidence["forecast"],
            "has_futures": futures is not None,
            "has_msp": msp is not None,
        },
        "msp": msp,
        "futures": futures,
        "timing": timing,
        "recommendations": recs[:limit],
    }
