import datetime as dt
import logging
import secrets

log = logging.getLogger(__name__)

from fastapi import Depends, FastAPI, HTTPException, Query, Security, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from app import config
from app import horizon_policy
from app.canonical import LegacyReadRefused
from app.db import connect
from app.ingestion import datagov
from app.ingestion import ncdex
from app.forecasting import engine
from app import recommend
from app import crop_view
from app import market
from app import amic

app = FastAPI(title="CropFresh Future Price Intelligence", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["GET"],
    allow_headers=["*"],
)


def staleness(age_days: int | None) -> bool:
    """REQ-11: stale when the canonical as-of is older than the 2-day
    freshness budget (or unknown). Stale is flagged, never hidden."""
    return not (age_days is not None and age_days <= 2)


def _conn(canonical_only: bool = True):
    """API connection. Farmer-facing reads get the canonical-only guard
    (REQ-10); ingest endpoints opt out because ingestion deliberately counts
    the legacy table while landing rows."""
    return connect(canonical_only=canonical_only)


@app.exception_handler(LegacyReadRefused)
def _legacy_read_refused(request, exc: LegacyReadRefused):
    # REQ-10: fail the read rather than serve legacy rows.
    return JSONResponse(status_code=503, content={"detail": str(exc)})


def httpx_client():
    import httpx
    return httpx.Client(headers=ncdex.HEADERS)


_admin_token_header = APIKeyHeader(
    name="X-Admin-Token", auto_error=False, description="Admin token (X-Admin-Token header)"
)


def require_admin(x_admin_token: str | None = Security(_admin_token_header)) -> None:
    """Guard for mutating /admin/* endpoints. Never echoes or logs the token."""
    token = config.ADMIN_API_TOKEN
    if not token:
        # Fail closed: an unconfigured server must not run open admin writes.
        raise HTTPException(503, "ADMIN_UNCONFIGURED: ADMIN_API_TOKEN is not set")
    if not x_admin_token or not secrets.compare_digest(x_admin_token, token):
        raise HTTPException(
            401,
            "UNAUTHORIZED: missing or invalid admin token",
            headers={"WWW-Authenticate": "X-Admin-Token"},
        )


@app.get("/api/v1/geo/cascade")
def geo_cascade(state: str | None = None, district: str | None = None):
    """State → District → City/Mandi cascade for the FPI-002 location picker.

    Reads mandi_geo only. One level is populated per call:
      no params        → states
      state            → districts of that state
      state + district → mandis (cities) of that district
    Unknown state or district → 404 with the standard error shape.
    """
    with _conn() as conn, conn.cursor() as cur:
        if state is None and district is None:
            cur.execute(
                """SELECT state, count(*) FROM mandi_geo
                   WHERE state IS NOT NULL AND state <> ''
                   GROUP BY state"""
            )
            rows = sorted(cur.fetchall(), key=lambda r: r[0])
            return {"states": [{"state": r[0], "mandis": r[1]} for r in rows],
                    "districts": [], "mandis": []}

        if district is None:
            cur.execute("SELECT 1 FROM mandi_geo WHERE state = %s LIMIT 1", [state])
            if cur.fetchone() is None:
                raise HTTPException(404, f"NOT_FOUND: state '{state}' is not in mandi_geo")
            cur.execute(
                """SELECT district, count(*) FROM mandi_geo
                   WHERE state = %s AND district IS NOT NULL AND district <> ''
                   GROUP BY district""",
                [state],
            )
            rows = sorted(cur.fetchall(), key=lambda r: r[0])
            return {"states": [], "districts": [{"district": r[0], "mandis": r[1]} for r in rows],
                    "mandis": []}

        cur.execute("SELECT 1 FROM mandi_geo WHERE state = %s LIMIT 1", [state])
        if cur.fetchone() is None:
            raise HTTPException(404, f"NOT_FOUND: state '{state}' is not in mandi_geo")
        cur.execute(
            """SELECT mandi, lat, lon FROM mandi_geo
               WHERE state = %s AND district = %s
                 AND mandi IS NOT NULL AND mandi <> ''
               ORDER BY mandi""",
            [state, district],
        )
        mandis = [{"mandi": r[0], "lat": r[1], "lon": r[2]} for r in cur.fetchall()]
        if not mandis:
            raise HTTPException(
                404, f"NOT_FOUND: district '{district}' not found under state '{state}'"
            )
        return {"states": [], "districts": [], "mandis": mandis}


@app.get("/api/v1/prices/current")
def prices_current(
    commodity: str | None = None,
    state: str | None = None,
    mandi: str | None = None,
    limit: int = Query(50, le=500),
    offset: int = 0,
):
    base = ("SELECT commodity_name AS commodity, market_name AS mandi, "
            "district_name AS district, state_name AS state, variety, grade, "
            "arrival_date, min_price, max_price, modal_price "
            "FROM market_intel.mandi_prices")
    conds, params = [], []
    if commodity:
        conds.append("commodity_name = %s"); params.append(commodity)
    if state:
        conds.append("state_name = %s"); params.append(state)
    if mandi:
        conds.append("market_name = %s"); params.append(mandi)
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT max(arrival_date) FROM market_intel.mandi_prices{where}", params)
        arrival = cur.fetchone()[0]
        if arrival is None:
            return {"as_of": None, "results": []}
        cur.execute(
            f"{base} WHERE arrival_date = %s{(' AND ' + ' AND '.join(conds)) if conds else ''} "
            "ORDER BY market_name, commodity_name LIMIT %s OFFSET %s",
            [arrival] + params + [limit, offset],
        )
        cols = [d.name for d in cur.description]
        results = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in results:
        r["arrival_date"] = r["arrival_date"].isoformat()
    return {"as_of": arrival.isoformat(), "results": results}


@app.get("/api/v1/prices/history")
def prices_history(
    commodity: str,
    mandi: str,
    from_: str = Query(alias="from"),
    to: str = Query(...),
):
    try:
        d_from = dt.date.fromisoformat(from_)
        d_to = dt.date.fromisoformat(to)
    except ValueError:
        raise HTTPException(422, "VALIDATION_ERROR: dates must be YYYY-MM-DD")
    if (d_to - d_from).days > 366:
        raise HTTPException(422, "VALIDATION_ERROR: range > 366 days")
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT arrival_date, min_price, max_price, modal_price
               FROM market_intel.mandi_prices
               WHERE commodity_name = %s AND market_name = %s
                 AND arrival_date BETWEEN %s AND %s
               ORDER BY arrival_date""",
            (commodity, mandi, d_from, d_to),
        )
        series = [
            {"arrival_date": r[0].isoformat(), "min_price": r[1],
             "max_price": r[2], "modal_price": r[3]}
            for r in cur.fetchall()
        ]
    return {"commodity": commodity, "mandi": mandi, "series": series}


@app.get("/api/v1/forecasts")
def forecasts(commodity: str, mandi: str, days: int = Query(default=14, le=30)):
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT forecast_for_date, horizon_days, forecast_price, ci_low, ci_high,
                      model, historical_accuracy, generated_at, stale,
                      evaluation_status, data_cutoff_date, aggregation_method
               FROM price_forecasts
               WHERE commodity = %s AND mandi = %s
                 AND generated_at = (SELECT max(generated_at) FROM price_forecasts
                                     WHERE commodity = %s AND mandi = %s)
               ORDER BY forecast_for_date
               LIMIT %s""",
            (commodity, mandi, commodity, mandi, days),
        )
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, "NOT_FOUND: no forecast exists for this commodity-mandi pair")
    fc = [
        {"forecast_for_date": r[0].isoformat(), "horizon_days": r[1],
         "forecast_price": r[2], "ci_low": r[3], "ci_high": r[4],
         "model": r[5], "historical_accuracy": r[6],
         "evaluation_status": r[9]}
        for r in rows
    ]
    generated_at, stale = rows[0][7], rows[0][8]
    # The source feed has gaps (e.g. archive ends 2026-04); a batch anchored to
    # an older series still tells the truth about where that series was heading,
    # but must never be presented as current. Flag rather than 404.
    if max(r[0] for r in rows) < dt.date.today():
        stale = True
    return {
        "commodity": commodity, "mandi": mandi,
        "generated_at": generated_at.isoformat(), "stale": stale,
        "disclaimer": ("Forecasts are estimates based on historical mandi "
                       "prices and may be inaccurate. Do not use them as the "
                       "sole basis for buying, selling, or storage decisions."),
        "forecasts": fc,
    }


@app.get("/api/v1/futures")
def futures(commodity: str):
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT contract_expiry, price, trade_date FROM futures_prices
               WHERE commodity = UPPER(%s) AND contract_expiry >= CURRENT_DATE
               ORDER BY contract_expiry""",
            (commodity,),
        )
        rows = cur.fetchall()
    if not rows:
        raise HTTPException(404, "NOT_FOUND: no futures data for this commodity")
    return {
        "commodity": commodity.upper(), "exchange": "NCDEX",
        "trade_date": rows[0][2].isoformat(),
        "contracts": [
            {"contract_expiry": r[0].isoformat(), "price": r[1]} for r in rows
        ],
    }


@app.get("/api/v1/forecasts/accuracy")
def accuracy(commodity: str):
    conn = _conn()
    try:
        mape = engine.mape_for_commodity(conn, commodity)
    finally:
        conn.close()
    if mape is None:
        return {"commodity": commodity, "mape_last_30d": None, "per_mandi": []}
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT mandi, avg(abs_error / NULLIF(actual_price, 0))
               FROM forecast_evaluations
               WHERE commodity = %s AND evaluated_at >= now() - interval '30 days'
               GROUP BY mandi""",
            (commodity,),
        )
        per_mandi = [{"mandi": m, "mape": float(v)} for m, v in cur.fetchall()]
    return {"commodity": commodity, "mape_last_30d": round(mape, 4), "per_mandi": per_mandi}


@app.get("/api/v1/accuracy/summary")
def accuracy_summary():
    """Live + backtest accuracy at a glance (live_monitoring.md).

    Reads `public.forecast_evaluations` — the rows the daily job's
    evaluate_yesterday() and scripts/backfill_evaluations.py actually write.
    Live metrics cover the trailing 14 days so a stale sample cannot masquerade
    as current accuracy."""
    with _conn() as conn, conn.cursor() as cur:
        # Scored rows only: lead_days >= 1 (a row issued on or after its target
        # date is not a forecast) and no look-ahead flag. 025 backfilled both.
        cur.execute("""
            SELECT count(*),
                   avg(abs_error / NULLIF(actual_price, 0)),
                   percentile_cont(0.5) WITHIN GROUP
                       (ORDER BY abs_error / NULLIF(actual_price, 0)),
                   avg((actual_price - forecast_price) / NULLIF(actual_price, 0)),
                   avg(direction_correct::int),
                   min(forecast_for_date), max(forecast_for_date),
                   count(DISTINCT commodity || '|' || mandi),
                   count(*) FILTER (WHERE quality_flag <> 'ok')
            FROM forecast_evaluations
            WHERE evaluated_at >= now() - interval '14 days'
              AND quality_flag = 'ok' AND lead_days >= 1""")
        (n, mape, medape, bias, diracc, d0, d1, series, excluded) = cur.fetchone()
        cur.execute("""
            SELECT CASE WHEN lead_days <= 3 THEN '1-3'
                        WHEN lead_days <= 7 THEN '4-7'
                        WHEN lead_days <= 14 THEN '8-14'
                        ELSE '15+' END AS bucket,
                   count(*),
                   round((avg(abs_error / NULLIF(actual_price, 0)) * 100)::numeric, 2),
                   round((percentile_cont(0.5) WITHIN GROUP
                       (ORDER BY abs_error / NULLIF(actual_price, 0)) * 100)::numeric, 2),
                   round((avg(direction_correct::int) * 100)::numeric, 2),
                   round((avg((actual_price - forecast_price)
                              / NULLIF(actual_price, 0)) * 100)::numeric, 2)
            FROM forecast_evaluations
            WHERE evaluated_at >= now() - interval '14 days'
              AND quality_flag = 'ok' AND lead_days >= 1
            GROUP BY 1 ORDER BY 1""")
        by_horizon = [
            {"horizon_bucket": b, "n": c,
             "mape_pct": float(m) if m is not None else None,
             "median_ape_pct": float(md) if md is not None else None,
             "directional_accuracy_pct": float(dd) if dd is not None else None,
             "bias_pct": float(bb) if bb is not None else None}
            for b, c, m, md, dd, bb in cur.fetchall()]
        # The selection-fold figure is a min over four models measured on the
        # folds that picked the winner. The holdout is the only number that
        # estimates unseen error; both are returned, labelled.
        cur.execute("""
            SELECT horizon_bucket, count(*),
                   round((avg(mape) * 100)::numeric, 2),
                   round((percentile_cont(0.5) WITHIN GROUP
                       (ORDER BY mape) * 100)::numeric, 2)
            FROM horizon_selection GROUP BY 1 ORDER BY 1""")
        backtest = [
            {"horizon_bucket": b, "pairs": c,
             "mean_mape_pct": float(mm) if mm is not None else None,
             "median_mape_pct": float(md) if md is not None else None}
            for b, c, mm, md in cur.fetchall()]
        cur.execute(
            """SELECT round((avg(holdout_mape) * 100)::numeric, 2), count(*)
               FROM model_selection
               WHERE (commodity, mandi) IN (
                     SELECT DISTINCT commodity, mandi
                       FROM forecast_evaluations
                      WHERE evaluated_at >= now() - interval '14 days')""")
        holdout_mape, holdout_pairs = cur.fetchone()
        cur.execute(
            """SELECT count(*) FILTER (WHERE evaluation_status='VALIDATED'),
                      count(*) FILTER (WHERE evaluation_status='NOT_RECOMMENDED'),
                      count(*) FILTER (WHERE evaluation_status='UNTESTED')
               FROM price_forecasts
               WHERE generated_at = (SELECT max(generated_at) FROM price_forecasts)""")
        validated, not_recommended, untested = cur.fetchone()
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
        (freshness,) = cur.fetchone()
        # REQ-11: ingestion freshness is the canonical store's own as-of date,
        # not a job-log row; the age drives the stale flag below.
        cur.execute("SELECT (CURRENT_DATE - max(arrival_date)) "
                    "FROM market_intel.mandi_prices")
        (freshness_age,) = cur.fetchone()
    freshness_ok = not staleness(freshness_age)
    return {
        "live": {
            "evaluated_forecasts": n,
            "series": series,
            "excluded_rows": excluded,
            "live_mape": round(float(mape) * 100, 2) if mape is not None else None,
            "median_ape_pct": round(float(medape) * 100, 2) if medape is not None else None,
            "bias_pct": round(float(bias) * 100, 2) if bias is not None else None,
            "bias_convention": "actual_minus_predicted",
            "directional_accuracy_pct": round(float(diracc) * 100, 2) if diracc is not None else None,
            "window": {"from": d0.isoformat() if d0 else None,
                       "to": d1.isoformat() if d1 else None, "days": 14},
            "by_horizon": by_horizon,
            "backtest_benchmark": backtest,
            "backtest_benchmark_basis": "selection_folds_min_of_4_models",
            "backtest_holdout_mape_pct": (float(holdout_mape)
                                          if holdout_mape is not None else None),
            "backtest_holdout_pairs": holdout_pairs,
        },
        "served": {
            "validated": validated, "not_recommended": not_recommended,
            "untested": untested,
        },
        "data_freshness": freshness.isoformat() if freshness else None,
        "data_freshness_age_days": freshness_age,
        "freshness_ok": freshness_ok,
        "stale": not freshness_ok,
        "data_as_of": freshness.isoformat() if freshness else None,
        "last_successful_ingestion": freshness.isoformat() if freshness else None,
        "disclaimer": ("Forecasts are estimates based on historical mandi "
                       "prices and may be inaccurate. Do not use them as the "
                       "sole basis for buying, selling, or storage decisions."),
    }


@app.get("/api/v1/best-price")
def best_price(
    commodity: str,
    limit: int = Query(default=10, le=50),
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    transport_rate: float = Query(default=1.0, ge=0, le=100),
    variety: str | None = None,
):
    """Rank mandis for a commodity. With lat/lon (the customer's village),
    ranking switches to net realisation: price minus estimated transport."""
    conn = _conn()
    origin = (lat, lon) if lat is not None and lon is not None else None
    try:
        result = recommend.recommend(conn, commodity, limit, origin=origin,
                                     transport_rate=transport_rate, variety=variety)
    finally:
        conn.close()
    if result["as_of"] is None:
        raise HTTPException(404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
    return result


@app.get("/api/v1/crop-view")
def crop_view_endpoint(
    commodity: str,
    days: int = Query(default=7, ge=1, le=30),
    lat: float | None = Query(default=None, ge=-90, le=90),
    lon: float | None = Query(default=None, ge=-180, le=180),
    mandi: str | None = None,
    state: str | None = None,
    district: str | None = None,
    radius_km: int = Query(default=100, ge=1, le=500),
    transport_rate: float = Query(default=1.0, ge=0, le=100),
):
    """Location-aware price + forecast view (FPI-002 phase C).

    Either lat+lon (wins) or `mandi` names the origin; with neither, the
    request falls back to a state/district-wide ranking. `days` slices the
    stored forecast horizon; confidence labels come from real backtests only."""
    if (lat is None) != (lon is None):
        raise HTTPException(422, "VALIDATION_ERROR: lat and lon must be given together")
    conn = _conn()
    try:
        # Commodity existence first: unknown commodity is 404 even when the
        # caller also omitted a location (which is otherwise a 422).
        with conn.cursor() as cur:
            cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices "
                        "WHERE commodity_name = %s",
                        (commodity,))
            if cur.fetchone()[0] is None:
                raise HTTPException(
                    404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
        if lat is None and lon is None and not mandi and not state and not district:
            raise HTTPException(
                422, "VALIDATION_ERROR: give lat+lon, a mandi, or a state/district filter")
        return crop_view.crop_view(
            conn, commodity, days=days, lat=lat, lon=lon, mandi=mandi,
            state=state, district=district, radius_km=radius_km,
            transport_rate=transport_rate)
    finally:
        conn.close()


@app.get("/api/v1/market/rates-nearby")
def market_rates_nearby(
    commodity: str,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    radius_km: int = Query(default=100, ge=1, le=500),
    max_results: int = Query(default=25, ge=1, le=100),
):
    """Latest daily mandi rate per nearby mandi (FPI-004).

    Distance is great-circle from the user's coordinates. Mandis without
    price data are listed with price: null — rates are never invented."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM market_intel.mandi_prices "
                        "WHERE commodity_name = %s LIMIT 1",
                        (commodity,))
            if cur.fetchone() is None:
                raise HTTPException(
                    404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
        return market.rates_nearby(conn, commodity, lat, lon,
                                   radius_km=radius_km, max_results=max_results)
    finally:
        conn.close()


@app.get("/api/v1/market/forecast")
def market_forecast_endpoint(
    commodity: str,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
    radius_km: int = Query(default=100, ge=1, le=500),
    days: int = Query(default=7, ge=1),
):
    """Location-aware forecast (FPI-004): scope is stated in the response —
    mandi-specific, nearby-market-blended, district-level, or no_data.
    Stored, gate-passing forecasts only; never fabricated. Horizon requests
    are decided by the horizon policy (REQ-27/28): invalid horizons are 422,
    a refused horizon is 200 with status unsupported_horizon_for_crop and no
    forecast value."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM market_intel.mandi_prices "
                        "WHERE commodity_name = %s LIMIT 1",
                        (commodity,))
            if cur.fetchone() is None:
                raise HTTPException(
                    404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
        decision = horizon_policy.evaluate(conn, commodity, days)
        if decision.invalid:
            raise HTTPException(422, decision.reason)
        if decision.refused:
            return horizon_policy.refusal_body(decision, commodity)
        return market.forecast_nearby(conn, commodity, lat, lon,
                                      radius_km=radius_km, days=days)
    finally:
        conn.close()


@app.get("/api/v1/recommendations/hit-rate")
def recommendation_hit_rate(commodity: str, days: int = Query(default=30, le=180)):
    """Score logged recommendations: did the market we ranked #1 yesterday stay
    in today's top 3 on cleaned prices? Per-day and overall hit rate."""
    conn = _conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """WITH top1 AS (
                       SELECT as_of, mandi FROM recommendation_log
                       WHERE commodity = %s AND rank = 1
                         AND as_of >= (SELECT max(as_of) FROM recommendation_log
                                       WHERE commodity = %s) - %s
                   )
                   SELECT t.as_of, t.mandi,
                          (SELECT rank FROM recommendation_log r
                           WHERE r.commodity = %s AND r.as_of = t.as_of + 1
                             AND r.mandi = t.mandi) AS rank_next_day
                   FROM top1 t ORDER BY t.as_of DESC""",
                (commodity, commodity, days, commodity),
            )
            rows = cur.fetchall()
    finally:
        conn.close()
    scored = [(d, m, r) for d, m, r in rows if r is not None]
    hits = sum(1 for _, _, r in scored if r <= 3)
    return {
        "commodity": commodity,
        "window_days": days,
        "days_scored": len(scored),
        "hit_rate_top3": round(hits / len(scored), 3) if scored else None,
        "detail": [{"as_of": d.isoformat(), "ranked_mandi": m,
                    "rank_next_day": r} for d, m, r in scored[:30]],
        "note": "Hit rate needs recommendations logged on consecutive days.",
    }


@app.get("/api/v1/commodities")
def commodities_list():
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT commodity_name AS commodity,
                      count(DISTINCT market_name) AS markets,
                      max(last_date) AS as_of
               FROM market_intel.commodity_mandi_data_quality
               GROUP BY 1 ORDER BY 1"""
        )
        rows = cur.fetchall()
    return {"commodities": [
        {"commodity": c, "markets": m, "as_of": a.isoformat()} for c, m, a in rows
    ]}


@app.get("/healthz")
def healthz():
    """Liveness: the process is up. Never touches the database."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz():
    """Readiness: the database answers one round trip.

    Deliberately not /admin/health — that endpoint aggregates ~28M rows and takes
    tens of seconds, which is useless as a container health check.
    """
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception as e:  # pragma: no cover - surfaced for ops
        raise HTTPException(status_code=503, detail=f"database unavailable: {e}")
    return {"status": "ready"}


@app.get("/admin/health")
def health():
    try:
        with _conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT max(arrival_date), count(*)\n                        FROM market_intel.mandi_prices")
            latest, total = cur.fetchone()
            cur.execute("SELECT max(trade_date), count(*) FROM futures_prices")
            f_latest, f_total = cur.fetchone()
            # FPI-003: coverage quality + recent failure alerts, so an ingest
            # outage is visible here without shell access to the server.
            from app.health import continuity_indicator, data_health
            from app.phase2 import reconcile
            coverage = data_health(conn)
            try:
                # A missing 031 must not blank the health read; aggregates only
                # (the per-series list stays in the daily job output).
                continuity = continuity_indicator(conn, detail=False)
            except Exception as e:  # pragma: no cover - surfaced for ops
                log.exception("admin health continuity check failed")
                continuity = {"ok": False, "error": f"{type(e).__name__} (details in server logs)"}
            try:
                # REQ-08: the latest reconciliation report, read from the log
                # table — never a count(*) over the canonical store per request.
                reconciliation = reconcile.latest(conn)
            except Exception as e:  # pragma: no cover - surfaced for ops
                log.exception("admin health reconciliation read failed")
                reconciliation = {"ok": False, "error": f"{type(e).__name__} (details in server logs)"}
            cur.execute("""SELECT created_at, job, severity, message
                           FROM job_alerts ORDER BY id DESC LIMIT 5""")
            recent_alerts = [
                {"at": c.isoformat(), "job": j, "severity": s, "message": m}
                for c, j, s, m in cur.fetchall()
            ]
        db = {
            "ok": True,
            "mandi_prices": {"latest_arrival_date": latest and latest.isoformat(), "rows": total},
            "futures_prices": {"latest_trade_date": f_latest and f_latest.isoformat(), "rows": f_total},
            "coverage": coverage,
            "continuity": continuity,
            "reconciliation": reconciliation,
            "recent_alerts": recent_alerts,
        }
    except Exception as e:  # pragma: no cover - surfaced for ops
        log.exception("admin health db check failed")
        db = {"ok": False, "error": f"{type(e).__name__} (details in server logs)"}
    return {"status": "ok", "time": dt.datetime.now().isoformat(), "db": db}


@app.post("/admin/ingest/mandi", dependencies=[Depends(require_admin)])
def trigger_mandi_ingest(max_pages: int | None = None):
    conn = _conn(canonical_only=False)
    try:
        return datagov.ingest(api_key=config.DATA_GOV_API_KEY, conn=conn, max_pages=max_pages)
    finally:
        conn.close()


@app.post("/admin/ingest/ncdex", dependencies=[Depends(require_admin)])
def trigger_ncdex_ingest(days: int = 1):
    conn = _conn(canonical_only=False)
    try:
        stored = 0
        with httpx_client() as client:
            for i in range(days):
                d = dt.date.today() - dt.timedelta(days=i + 1)
                stored += ncdex.ingest_day(conn, d, client)
        return {"days": days, "rows_stored": stored}
    finally:
        conn.close()


@app.post("/admin/amic/bulletin", dependencies=[Depends(require_admin)])
async def upload_amic_bulletin(
    file: UploadFile,
    published_period: str = Query(...),
    crops_covered: str = Query(..., description="comma-separated crop names"),
    uploaded_by: str | None = None,
):
    pdf_bytes = await file.read()
    conn = _conn(canonical_only=False)
    try:
        return amic.store_bulletin(
            conn, pdf_bytes, published_period,
            [c.strip() for c in crops_covered.split(",") if c.strip()],
            uploaded_by,
        )
    finally:
        conn.close()


@app.post("/admin/amic/forecast", dependencies=[Depends(require_admin)])
def key_amic_forecasts(req: amic.KeyingRequest):
    """Manual keying of verified AMIC seasonal forecasts (PDF parsing is out
    of MVP). Rows land in price_forecasts with model='angrau-amic'."""
    conn = _conn(canonical_only=False)
    try:
        return amic.key_forecasts(conn, req)
    finally:
        conn.close()


@app.post("/admin/forecast/run", dependencies=[Depends(require_admin)])
def trigger_forecast_run():
    conn = _conn()
    try:
        return engine.run_daily(conn)
    finally:
        conn.close()
