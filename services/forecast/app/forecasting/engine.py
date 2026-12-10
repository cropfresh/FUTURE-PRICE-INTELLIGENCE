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


def _seasonal_naive(prices, horizon):
    if len(prices) < WEEKLY_SEASONAL:
        return None
    return np.resize(prices[-WEEKLY_SEASONAL:], horizon).astype(float)


def _moving_avg(prices, horizon, window=14):
    if len(prices) < window:
        return None
    return np.full(horizon, prices[-window:].mean())


def _lgbm_features(prices: np.ndarray, idx: int, last_date) -> list[float] | None:
    """Feature vector for predicting the day at position idx (0-based in the
    extended series). Lags + rolling stats + calendar features."""
    if idx < 28:
        return None
    window = prices[max(0, idx - 60):idx]
    # Target-day date: idx == len(prices)-1 is the last observed day.
    target_date = last_date + dt.timedelta(days=idx - (len(prices) - 1))
    return [
        prices[idx - 1],
        prices[idx - 2],
        prices[idx - 3],
        prices[idx - 7],
        prices[idx - 14],
        prices[idx - 28],
        window[-7:].mean(),
        window[-14:].mean(),
        window[-30:].mean(),
        window[-7:].std(),
        (prices[idx - 1] / window[-7:].mean()) if window[-7:].mean() else 1.0,
        target_date.weekday(),
        target_date.month,
        target_date.day,
    ]


def _lightgbm(prices, horizon, last_date):
    """Gradient-boosted regression on lag/rolling/calendar features."""
    try:
        import lightgbm as lgb
    except ImportError:
        return None
    if len(prices) < LGBM_MIN_TRAIN:
        return None
    X, y = [], []
    for idx in range(28, len(prices)):
        feats = _lgbm_features(prices, idx, last_date)
        if feats is None:
            continue
        X.append(feats)
        y.append(prices[idx])
    if len(X) < 60:
        return None
    model = lgb.LGBMRegressor(
        n_estimators=300, learning_rate=0.05, num_leaves=31,
        min_child_samples=20, subsample=0.9, colsample_bytree=0.9,
        verbose=-1,
    )
    model.fit(np.array(X), np.array(y))
    # Recursive multi-step: extend the series one day at a time.
    ext = prices.copy()
    preds = []
    for _ in range(horizon):
        feats = _lgbm_features(ext, len(ext), last_date)
        if feats is None:
            return None
        p = float(model.predict(np.array([feats]))[0])
        ext = np.append(ext, p)
        preds.append(p)
    return np.array(preds)


def _ensemble(prices, horizon):
    """Median of seasonal_naive / moving_avg / Holt-Winters point forecasts.
    More robust than any single member on volatile series."""
    parts = []
    sn = _seasonal_naive(prices, horizon)
    if sn is not None:
        parts.append(sn)
    ma = _moving_avg(prices, horizon)
    if ma is not None:
        parts.append(ma)
    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing

        if len(prices) >= 14:
            es = ExponentialSmoothing(
                prices, trend="add", seasonal="add",
                seasonal_periods=WEEKLY_SEASONAL).fit(optimized=True)
            parts.append(np.asarray(es.forecast(horizon), dtype=float))
    except Exception:
        pass
    if len(parts) < 2:
        return None
    return np.median(parts, axis=0)


def _fit_model(prices, horizon, model: str, last_date=None):
    """Dispatch by model name chosen by the backtest harness."""
    if model == "lightgbm":
        return _lightgbm(prices, horizon, last_date) if last_date else None
    if model == "seasonal_naive":
        return _seasonal_naive(prices, horizon)
    if model == "moving_avg":
        return _moving_avg(prices, horizon)
    if model == "ensemble":
        return _ensemble(prices, horizon)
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
                    model: str | None = None) -> list[dict]:
    """series: ascending [(date, price)]. Returns [{date, price, ci_low, ci_high}].

    `model` is the backtest winner from model_selection (seasonal_naive /
    moving_avg); anything else falls back to Holt-Winters."""
    if len(series) < MIN_HISTORY:
        return []

    prices = np.array([float(p) for _, p in series], dtype=float)
    last_date = series[-1][0]
    residual_std = float(np.std(np.diff(prices))) if len(prices) > 2 else float(np.std(prices)) * 0.1
    residual_std = max(residual_std, float(np.mean(prices)) * 0.01)

    forecasts = _fit_model(prices, horizon, model, last_date=last_date) if model else None
    if forecasts is None:
        try:
            from statsmodels.tsa.holtwinters import ExponentialSmoothing

            es = ExponentialSmoothing(
                prices,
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
    from app.forecasting.series import load_daily_actuals
    with conn.cursor() as cur:
        cur.execute(
            """SELECT commodity, mandi, forecast_price, model, horizon_days
               FROM price_forecasts
               WHERE forecast_for_date = %s""",
            (yesterday,),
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
        inserted = 0
        for commodity, mandi, forecast_price, model, horizon_days in rows:
            actual = actuals.get((commodity, mandi))
            if actual is None:
                continue
            cur.execute(
                """INSERT INTO forecast_evaluations
                       (commodity, mandi, forecast_for_date, forecast_price,
                        actual_price, abs_error, model, horizon_days)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT DO NOTHING""",
                (commodity, mandi, yesterday, forecast_price, actual,
                 abs(float(actual) - float(forecast_price)), model,
                 int(horizon_days)),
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
                """SELECT DISTINCT commodity AS commodity, mandi AS mandi
                   FROM mandi_prices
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
