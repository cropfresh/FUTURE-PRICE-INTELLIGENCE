"""Deterministic baseline models for Phase 3.

Pure functions only: predict() receives the historical series and an origin
date and may read observations with date <= origin — nothing else. Sparse
series degrade down a fixed fallback chain (moving average -> seasonal-naive
-> naive) so every model stays defined on gapped data; a series with no
observation at or before the origin yields None and the backtest skips that
point for every model (paired fairness).
"""

import datetime as dt
import statistics

MODELS = ("naive", "seasonal_naive", "ma7", "ma30")
MODEL_VERSION = "baseline-v1"

# Moving-average parameters: model -> (window_days, min_observations).
# Below min_observations the model falls back to seasonal_naive.
MA_PARAMS = {"ma7": (7, 2), "ma30": (30, 5)}


def _last_on_or_before(series, cutoff):
    """(date, price) of the last observation with date <= cutoff, else None."""
    for d, price in reversed(series):
        if d <= cutoff:
            return d, price
    return None


def _price_on(series, day):
    """Price observed exactly on `day` (series sorted ascending), else None."""
    for d, price in reversed(series):
        if d == day:
            return price
        if d < day:
            return None
    return None


def naive(series, origin, horizon):
    """Last observed price on or before the origin."""
    hit = _last_on_or_before(series, origin)
    return None if hit is None else hit[1]


def seasonal_naive(series, origin, horizon):
    """Price one week before the target when observable, else the last
    same-weekday observation, else naive.

    The direct lookback target-7d is used ONLY when it is <= origin: for
    horizons > 7 it would reach into the future and leak.
    """
    target = origin + dt.timedelta(days=horizon)
    direct = target - dt.timedelta(days=7)
    if direct <= origin:
        price = _price_on(series, direct)
        if price is not None:
            return price
    for d, price in reversed(series):
        if d > origin:
            continue
        if d.weekday() == target.weekday():
            return price
    return naive(series, origin, horizon)


def moving_average(series, origin, horizon, window_days, min_obs):
    """Mean price over the trailing calendar window (origin-window, origin].

    Falls back to seasonal_naive when the window holds fewer than min_obs
    observations — sparse series degrade honestly instead of averaging a
    single stale point.
    """
    window_start = origin - dt.timedelta(days=window_days)
    values = [p for d, p in series if window_start < d <= origin]
    if len(values) >= min_obs:
        return statistics.fmean(values)
    return seasonal_naive(series, origin, horizon)


def predict(model, series, origin, horizon):
    """Dispatch to a model; returns the forecast price or None."""
    if not series or _last_on_or_before(series, origin) is None:
        return None
    if model == "naive":
        return naive(series, origin, horizon)
    if model == "seasonal_naive":
        return seasonal_naive(series, origin, horizon)
    if model in MA_PARAMS:
        window_days, min_obs = MA_PARAMS[model]
        return moving_average(series, origin, horizon, window_days, min_obs)
    raise ValueError(f"unknown model {model!r}")
