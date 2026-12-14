"""Baseline forecasting per (commodity, mandi).

Model ladder (per tech-stack doc): SARIMA/ETS baseline first; LightGBM later
when history is sufficient. This module ships the baseline: Holt-Winters
(exponential smoothing with trend + weekly seasonality) from statsmodels,
falling back to a 7-day moving average when statsmodels is unavailable.

The API NEVER fabricates a forecast: pairs with < MIN_HISTORY days of history
get no forecast (endpoint returns 404).
"""

import datetime as dt
import logging
import os

import numpy as np
import psycopg

log = logging.getLogger(__name__)

MIN_HISTORY = 14          # days of history required to forecast at all
HORIZON_DAYS = 7          # baseline horizon; API caps at 30
WEEKLY_SEASONAL = 7
LGBM_MIN_TRAIN = 90       # min history before the ladder promotes LightGBM
# Pairs whose backtested MAPE exceeds this are not forecast: the series is too
# volatile for a trustworthy 7-day prediction. The pair simply gets no new
# forecast (existing rows age out and surface as stale) instead of a misleading one.
GATE_MAPE = 0.12
# An origin older than this cannot be called an origin: the model would be
# describing a different market week. Beyond it the pair gets no forecast.
MAX_ORIGIN_GAP_DAYS = int(os.environ.get("FPI_MAX_ORIGIN_GAP_DAYS", "14"))
# A series seen on fewer than this many days in the last 90 cannot support lags.
MIN_OBS_90D = int(os.environ.get("FPI_MIN_OBS_90D", "20"))


class _ModelFamily(dict):
    """Model name -> family, shared with the evaluation writer."""

    def __missing__(self, key):  # unknown models keep their own name
        return key


MODEL_FAMILY = _ModelFamily({
    "lightgbm": "lightgbm", "xgboost": "xgboost", "catboost": "catboost",
    "ensemble": "ensemble", "ridge": "linear", "linear": "linear",
    "ets": "ets", "holt_winters": "ets", "sarima": "arima", "arima": "arima",
    "naive": "naive", "seasonal_naive": "seasonal_naive",
    "moving_avg": "moving_avg",
})


def model_family(model: str | None) -> str | None:
    if not model:
        return None
    return MODEL_FAMILY[model.lower()]


def _calendar_window(dates, prices, as_of, window_days):
    """Observations inside the last `window_days` calendar days of `as_of`."""
    if as_of is None:
        return list(prices[-window_days:])
    return [p for d, p in zip(dates, prices)
            if as_of - dt.timedelta(days=window_days) < d <= as_of]


def _seasonal_naive(prices, horizon, dates=None, as_of=None):
    """Same-period-last-year, not "last seven rows repeated".

    For each target day the value comes from the observation nearest to
    `target - 365d` within a +/-7 day window. The previous implementation did
    `np.resize(prices[-7:], horizon)`, which on a gap-ridden series (the
    2026-04-22..11-25 hole) replays April and December prices alternately and
    produced a 600 forecast against an 1800 market.
    """
    if not len(prices):
        return None
    if dates is None or as_of is None:
        # Legacy call style (no dates): keep the old shape but say so.
        if len(prices) < WEEKLY_SEASONAL:
            return None
        return np.resize(prices[-WEEKLY_SEASONAL:], horizon).astype(float)
    by_day = {d: p for d, p in zip(dates, prices)}
    out, hits = [], 0
    for h in range(1, horizon + 1):
        target = as_of + dt.timedelta(days=h) - dt.timedelta(days=365)
        best = None
        for delta in range(0, 8):
            for cand in ((target - dt.timedelta(days=delta)),
                         (target + dt.timedelta(days=delta))):
                if cand in by_day:
                    best = by_day[cand]
                    break
            if best is not None:
                break
        if best is None:
            best = prices[-1]
        else:
            hits += 1
        out.append(float(best))
    if hits < max(1, horizon // 3):
        return None
    return np.array(out)


def _naive(prices, horizon, dates=None, as_of=None):
    """Last observed price, held flat: the floor every model must beat."""
    if not len(prices):
        return None
    return np.full(horizon, float(prices[-1]))


def _moving_avg(prices, horizon, window=14, dates=None, as_of=None):
    """Mean of the observations inside the last `window` calendar days."""
    recent = _calendar_window(dates, prices, as_of, window) \
        if dates is not None and as_of is not None else list(prices[-window:])
    if len(recent) < 3:
        return None
    return np.full(horizon, float(np.mean(recent)))


def _cal_lag(dates, prices, as_of, days):
    """Last price observed on or before `as_of - days` (calendar lag)."""
    if not dates:
        return None
    cutoff = as_of - dt.timedelta(days=days)
    for d, p in zip(reversed(dates), reversed(prices)):
        if d <= cutoff:
            return float(p)
    return None


def _win(dates, prices, as_of, days):
    """Values observed in (as_of - days, as_of]."""
    return [p for d, p in zip(dates, prices)
            if as_of - dt.timedelta(days=days) < d <= as_of]


def _lgbm_features(dates, prices, origin, horizon):
    """Leakage-safe feature vector for a target at `origin + horizon`.

    Every lag here is a *calendar* lag resolved against `origin`; the previous
    implementation indexed the price array by row (`prices[idx - 7]`), which on
    a series with multi-month holes read April when the model asked for "a week
    ago".
    """
    cur = _cal_lag(dates, prices, origin, 0)
    if cur is None:
        return None
    w7, w14, w30 = (_win(dates, prices, origin, d) for d in (7, 14, 30))
    w90 = _win(dates, prices, origin, 90)
    mean = lambda w: float(np.mean(w)) if w else None  # noqa: E731
    std = lambda w: float(np.std(w)) if len(w) > 1 else 0.0  # noqa: E731
    gap = (origin - max(d for d in dates if d <= origin)).days
    return [
        cur,
        _cal_lag(dates, prices, origin, 7),
        _cal_lag(dates, prices, origin, 14),
        _cal_lag(dates, prices, origin, 28),
        _cal_lag(dates, prices, origin, 365),
        mean(w7), mean(w14), mean(w30), mean(w90),
        std(w7), std(w30),
        (cur / mean(w7)) if mean(w7) else 1.0,
        float(origin.month), float(origin.isoweekday()), float(origin.isocalendar()[1]),
        float(horizon), float(gap), float(len(w90)),
    ]


def _lightgbm(dates, prices, horizon, as_of=None):
    """Direct multi-horizon LightGBM: one model, horizon as a feature.

    Trained on (origin, horizon) -> price at origin+horizon pairs drawn from
    observations, so the 28-day-ahead call is a direct fit, never a 28-step
    recursive rollout. Returns None when history is too thin.
    """
    try:
        import lightgbm as lgb
    except ImportError:
        return None
    if len(prices) < LGBM_MIN_TRAIN:
        return None
    origin = as_of or dates[-1]
    obs = list(zip(dates, prices))[-900:]
    X, y = [], []
    for target_date, target_price in obs:
        for h in range(1, horizon + 1):
            o = target_date - dt.timedelta(days=h)
            if o >= origin:
                continue
            feats = _lgbm_features(dates, prices, o, h)
            if feats is None or any(v is None for v in feats):
                continue
            X.append(feats)
            y.append(float(target_price))
    if len(X) < 120:
        return None
    model = lgb.LGBMRegressor(
        n_estimators=250, learning_rate=0.05, num_leaves=31,
        min_child_samples=20, subsample=0.9, colsample_bytree=0.9,
        verbose=-1,
    )
    model.fit(np.array(X), np.array(y))
    out = []
    for h in range(1, horizon + 1):
        feats = _lgbm_features(dates, prices, origin, h)
        if feats is None or any(v is None for v in feats):
            return None
        out.append(float(model.predict(np.array([feats]))[0]))
    return np.array(out)


def _ensemble(prices, horizon, dates=None, as_of=None):
    """Median of seasonal_naive / moving_avg / Holt-Winters point forecasts.
    More robust than any single member on volatile series."""
    parts = []
    sn = _seasonal_naive(prices, horizon, dates, as_of)
    if sn is not None:
        parts.append(sn)
    ma = _moving_avg(prices, horizon, dates=dates, as_of=as_of)
    if ma is not None:
        parts.append(ma)
    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        recent = _calendar_window(dates, prices, as_of, 120) \
            if dates is not None and as_of is not None else list(prices)
        if len(recent) >= 14:
            es = ExponentialSmoothing(
                recent, trend="add", seasonal="add",
                seasonal_periods=WEEKLY_SEASONAL).fit(optimized=True)
            parts.append(np.asarray(es.forecast(horizon), dtype=float))
    except Exception:
        pass
    if len(parts) < 2:
        return None
    return np.median(parts, axis=0)


def _fit_model(prices, horizon, model: str, last_date=None,
               dates=None, as_of=None):
    """Dispatch by model name chosen by the backtest harness."""
    if model == "lightgbm":
        return _lightgbm(dates, prices, horizon, as_of) if dates else None
    if model == "naive":
        return _naive(prices, horizon)
    if model == "seasonal_naive":
        return _seasonal_naive(prices, horizon, dates, as_of)
    if model == "moving_avg":
        return _moving_avg(prices, horizon, dates=dates, as_of=as_of)
    if model == "ensemble":
        return _ensemble(prices, horizon, dates, as_of)
    return None  # holt_winters handled in forecast_series


def best_model_for(conn, commodity: str, mandi: str) -> tuple[str | None, float | None]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT best_model, mape FROM model_selection WHERE commodity = %s AND mandi = %s",
            (commodity, mandi),
        )
        r = cur.fetchone()
    return (r[0], float(r[1])) if r else (None, None)


def load_series(conn: psycopg.Connection, commodity: str, mandi: str) -> list[tuple]:
    # Single shared loader (app.forecasting.series) — the served series and the
    # backtested series are the same data by construction, not by convention.
    from app.forecasting.series import load_daily_series
    with conn.cursor() as cur:
        dates, prices, _ = load_daily_series(cur, commodity, mandi)
    return list(zip(dates, prices))


def forecast_series(series: list[tuple], horizon: int = HORIZON_DAYS,
                    model: str | None = None, as_of=None) -> list[dict]:
    """series: ascending [(date, price)]. Returns [{date, price, ci_low, ci_high}].

    `model` is the backtest winner from model_selection (seasonal_naive /
    moving_avg / lightgbm / naive); anything else falls back to Holt-Winters.

    Returns [] when the series cannot support a forecast: an origin older than
    MAX_ORIGIN_GAP_DAYS, or fewer than MIN_OBS_90D observations in the last 90
    days. An empty answer is honest — the API reports `insufficient_history`
    rather than serving a level from a different season.
    """
    if len(series) < MIN_HISTORY:
        return []

    dates = [d for d, _ in series]
    prices = np.array([float(p) for _, p in series], dtype=float)
    origin = as_of or dates[-1]
    gap_days = (origin - max(d for d in dates if d <= origin)).days \
        if any(d <= origin for d in dates) else 10 ** 6
    obs_90 = sum(1 for d in dates if origin - dt.timedelta(days=90) < d <= origin)
    if gap_days > MAX_ORIGIN_GAP_DAYS or obs_90 < MIN_OBS_90D:
        log.info("no forecast for %s: gap_age=%sd obs_90d=%s (limits %s/%s)",
                 series[-1], gap_days, obs_90, MAX_ORIGIN_GAP_DAYS, MIN_OBS_90D)
        return []

    last_date = dates[-1]
    residual_std = float(np.std(np.diff(prices))) if len(prices) > 2 else float(np.std(prices)) * 0.1
    residual_std = max(residual_std, float(np.mean(prices)) * 0.01)

    forecasts = _fit_model(prices, horizon, model, last_date=last_date,
                           dates=dates, as_of=origin) if model else None
    if forecasts is None:
        try:
            from statsmodels.tsa.holtwinters import ExponentialSmoothing

            recent = _calendar_window(dates, prices, origin, 120)
            es = ExponentialSmoothing(
                recent if len(recent) >= 14 else prices,
                trend="add",
                seasonal="add",
                seasonal_periods=WEEKLY_SEASONAL if len(prices) >= 2 * WEEKLY_SEASONAL else None,
            ).fit(optimized=True)
            forecasts = np.asarray(es.forecast(horizon), dtype=float)
        except Exception as e:  # statsmodels missing or not converging
            log.warning("Holt-Winters failed (%s); using moving-average fallback", e)
            window = prices[-WEEKLY_SEASONAL:].mean()
            step = (prices[-1] - prices[-WEEKLY_SEASONAL]) / max(WEEKLY_SEASONAL, 1)
            forecasts = window + step * np.arange(1, horizon + 1)

    out = []
    # Floor at 0 only. No monotonic accumulate by default: real prices fall,
    # and a forecast that cannot fall understates downside risk (FPI-003).
    # FPI_CONSTRAINT (FPI-003+ / forecast-overhaul):
    #   "none" (default)      — raw model output, decreases allowed
    #   "daily_pct"           — clamp each day's change vs previous day to
    #                           +/- FPI_MAX_DAILY_PCT (e.g. 15)
    #   "range_floor_ceiling" — clamp within [min,max] of the last
    #                           FPI_RANGE_WINDOW observed prices
    constraint = os.environ.get("FPI_CONSTRAINT", "none")
    daily_pct = float(os.environ.get("FPI_MAX_DAILY_PCT", "15")) / 100.0
    range_window = int(os.environ.get("FPI_RANGE_WINDOW", "30"))
    if constraint == "daily_pct":
        clamped = [max(forecasts[0], 0.0)]
        for f in forecasts[1:]:
            prev = clamped[-1]
            clamped.append(max(min(f, prev * (1 + daily_pct)),
                               prev * (1 - daily_pct), 0.0))
        forecasts = np.array(clamped)
    elif constraint == "range_floor_ceiling":
        recent = prices[-min(range_window, len(prices)):]
        forecasts = np.clip(forecasts, float(recent.min()), float(recent.max()))
    forecasts = np.maximum(forecasts, 0.0)
    for i, f in enumerate(forecasts):
        d = last_date + dt.timedelta(days=i + 1)
        ci = 1.96 * residual_std * ((i + 1) ** 0.5)
        out.append({
            "forecast_for_date": d,
            "horizon_days": i + 1,
            "forecast_price": round(float(f), 2),
            "ci_low": round(float(f - ci), 2),
            "ci_high": round(float(f + ci), 2),
        })
    return out


def evaluate_yesterday(conn: psycopg.Connection,
                       for_date: dt.date | None = None) -> int:
    """Compare forecasts made for a date against actual reported prices.

    Defaults to yesterday (the daily-job case); pass a date to backfill
    evaluations for days where both forecast and actual exist."""
    yesterday = for_date or (dt.date.today() - dt.timedelta(days=1))
    from app.forecasting.series import load_daily_actuals, load_series_until
    with conn.cursor() as cur:
        # One issuing run per key. A daily re-run rewrites the same rolling
        # window, so the table holds several rows for one target date; a row
        # whose generated_at is after its forecast date is not a forecast and
        # must never be scored as one. Prefer a run made on or before the
        # target, latest such run first.
        cur.execute(
            """SELECT DISTINCT ON (commodity, mandi, horizon_days, model)
                      commodity, mandi, forecast_price, model, horizon_days,
                      generated_at, data_cutoff_date
               FROM price_forecasts
               WHERE forecast_for_date = %s
               ORDER BY commodity, mandi, horizon_days, model,
                        (generated_at IS NOT NULL
                         AND generated_at::date <= %s) DESC,
                        generated_at DESC NULLS LAST""",
            (yesterday, yesterday),
        )
        rows = cur.fetchall()
        if not rows:
            return 0
        # The actual is the same daily aggregate the forecaster was fitted on
        # (not a raw row): a pair/date can have several variety/grade rows.
        # Load it only when there is something to score: it aggregates the
        # whole date, which is a wide scan on a multi-million-row table.
        actuals = load_daily_actuals(cur, yesterday)
        if not actuals:
            return 0
        # Direction is judged against the last price actually OBSERVED on or
        # before the origin date, not against the calendar origin day: with the
        # 2026-04-22..11-25 upstream hole the origin day is often absent, and
        # judging against it left 131 of 559 rows with a NULL direction when
        # the direction was in fact knowable. A baseline older than the
        # lookback is not used — a stale level is not an origin.
        lookback = 60
        series_cache: dict[tuple[str, str], tuple[list, list]] = {}

        def origin_price(pair: tuple[str, str], origin: dt.date):
            if pair not in series_cache:
                dates, prices, _ = load_series_until(
                    cur, pair[0], pair[1], yesterday)
                series_cache[pair] = (dates, prices)
            dates, prices = series_cache[pair]
            idx = [i for i, d in enumerate(dates) if d <= origin]
            if not idx:
                return None, None
            obs_date, price = dates[idx[-1]], prices[idx[-1]]
            gap = (origin - obs_date).days
            if gap > lookback:
                return None, gap
            return price, gap

        inserted = 0
        for (commodity, mandi, forecast_price, model, horizon_days,
             generated_at, data_cutoff) in rows:
            actual = actuals.get((commodity, mandi))
            if actual is None:
                continue
            f, a = float(forecast_price), float(actual)
            signed = (f - a) / a if a else None
            horizon = int(horizon_days) if horizon_days is not None else None
            # The lead is what the market actually had to move: the run's own
            # data cutoff to the target date. The window offset (horizon_days)
            # is not that number, because every daily run rewrites the window.
            lead = ((yesterday - data_cutoff).days
                    if data_cutoff is not None else horizon)
            origin_date = (yesterday - dt.timedelta(days=lead)
                           if lead is not None else None)
            o, gap = (origin_price((commodity, mandi), origin_date)
                      if origin_date else (None, None))
            direction = None
            if o is not None:
                direction = bool((f >= o) == (a >= o))
            quality = ("lookahead" if generated_at is not None
                       and generated_at.date() > yesterday
                       else "no_origin" if o is None else "ok")
            cur.execute(
                """INSERT INTO forecast_evaluations
                       (commodity, mandi, forecast_for_date, forecast_price,
                        actual_price, abs_error, signed_pct_error, pct_error,
                        direction_correct, actual_arrival_date,
                        model, horizon_days, origin_date, origin_price,
                        gap_age_days, model_family, lead_days, bias_error,
                        bias_pct, forecast_generated_at, quality_flag)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (commodity, mandi, forecast_for_date,
                                horizon_days, model)
                   DO UPDATE SET
                       forecast_price = EXCLUDED.forecast_price,
                       actual_price = EXCLUDED.actual_price,
                       abs_error = EXCLUDED.abs_error,
                       signed_pct_error = EXCLUDED.signed_pct_error,
                       pct_error = EXCLUDED.pct_error,
                       direction_correct = EXCLUDED.direction_correct,
                       actual_arrival_date = EXCLUDED.actual_arrival_date,
                       origin_date = EXCLUDED.origin_date,
                       origin_price = EXCLUDED.origin_price,
                       gap_age_days = EXCLUDED.gap_age_days,
                       model_family = EXCLUDED.model_family,
                       lead_days = EXCLUDED.lead_days,
                       bias_error = EXCLUDED.bias_error,
                       bias_pct = EXCLUDED.bias_pct,
                       forecast_generated_at = EXCLUDED.forecast_generated_at,
                       quality_flag = EXCLUDED.quality_flag""",
                (commodity, mandi, yesterday, forecast_price, actual,
                 abs(a - f), signed, abs(signed) if signed is not None else None,
                 direction, yesterday, model, horizon, origin_date, o, gap,
                 model_family(model), lead, a - f,
                 (a - f) / a if a else None, generated_at, quality),
            )
            inserted += cur.rowcount
    return inserted


def mape_for_commodity(conn: psycopg.Connection, commodity: str,
                       window_days: int = 30) -> float | None:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT avg(abs_error / NULLIF(actual_price, 0))
               FROM forecast_evaluations
               WHERE commodity = %s
                 AND evaluated_at >= now() - %s::interval""",
            (commodity, f"{window_days} days"),
        )
        v = cur.fetchone()[0]
    return float(v) if v is not None else None


def run_daily(conn: psycopg.Connection, horizon: int | None = None,
              pairs: list[tuple] | None = None) -> dict:
    """Generate forecasts for all (or selected) (commodity, mandi) pairs.

    `horizon` defaults to FPI_HORIZON_DAYS from the environment (7 unless
    FPI-002 phase B2 raises it to 30)."""
    if horizon is None:
        from app import config
        horizon = config.FPI_HORIZON_DAYS
    if pairs is None:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT DISTINCT commodity_name AS commodity,
                                  market_name AS mandi
                   FROM market_intel.mandi_prices
                   WHERE modal_price IS NOT NULL""")
            pairs = cur.fetchall()

    generated = gated = skipped = ungated_skipped = 0
    # FPI-003: a pair with no backtest row has no evidence it can be
    # predicted — don't serve it as if it passed the gate. Set
    # FPI_SERVE_UNGATED=1 to serve it anyway (e.g. a first run before the
    # backtest has ever populated); such rows keep historical_accuracy NULL.
    serve_ungated = os.environ.get("FPI_SERVE_UNGATED", "0") == "1"
    now = dt.datetime.now(dt.timezone.utc)
    for commodity, mandi in pairs:
        series = load_series(conn, commodity, mandi)
        model_name, backtest_mape = best_model_for(conn, commodity, mandi)
        # Accuracy gate: skip pairs the backtest showed we cannot predict well.
        if backtest_mape is not None and backtest_mape > GATE_MAPE:
            gated += 1
            continue
        if backtest_mape is None and not serve_ungated:
            ungated_skipped += 1
            continue
        fcs = forecast_series(series, horizon, model_name)
        if not fcs:
            skipped += 1
            continue
        mape = backtest_mape  # None for explicitly-ungated pairs: no fake fallback
        stored_model = model_name or "holt-winters"
        from app.forecasting.series import describe_method
        eval_status = "VALIDATED" if (mape is not None and mape <= GATE_MAPE) else (
            "NOT_RECOMMENDED" if mape is not None else "UNTESTED")
        with conn.cursor() as cur:
            for f in fcs:
                # Validation: finite, non-negative, future dates only.
                if not (np.isfinite(f["forecast_price"]) and f["forecast_price"] >= 0
                        and f["forecast_for_date"] > series[-1][0]):
                    raise ValueError(f"invalid forecast {f} for {commodity}/{mandi}")
                cur.execute(
                    """INSERT INTO price_forecasts
                           (commodity, mandi, forecast_for_date, horizon_days,
                            forecast_price, ci_low, ci_high, model,
                            model_version, historical_accuracy, generated_at, stale,
                            data_cutoff_date, aggregation_method,
                            forecast_generated_at, evaluation_status)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, false,
                               %s, %s, %s, %s)
                       ON CONFLICT (commodity, mandi, forecast_for_date, generated_at)
                       DO NOTHING""",
                    (commodity, mandi, f["forecast_for_date"], f["horizon_days"],
                     f["forecast_price"], f["ci_low"], f["ci_high"],
                     stored_model, "backtested-1", mape, now,
                     series[-1][0], describe_method(), now, eval_status),
                )
        generated += 1
    evaluated = evaluate_yesterday(conn)
    return {"pairs_forecast": generated, "pairs_skipped": skipped,
            "pairs_gated": gated, "pairs_ungated_skipped": ungated_skipped,
            "horizon_days": horizon,
            "evaluations_yesterday": evaluated, "generated_at": now.isoformat()}
