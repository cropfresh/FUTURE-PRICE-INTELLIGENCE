"""Rolling-origin walk-forward backtesting for the baseline models.

Origin rules (deterministic, no randomness): candidate origins are anchored
at the series' first observation and spaced ORIGIN_SPACING_DAYS apart. An
origin is eligible when the series has >= MIN_OBS_TOTAL observations at or
before it and >= MIN_OBS_PRIOR_90D within the prior 90 days; the last
MAX_ORIGINS eligible origins are kept.

Scoring rules: a fold/horizon point exists only when an actual price is
observed on the exact target date (origin + h) — actuals are never
forward-filled. Every model is scored on the same point set per (series,
horizon): a point where any model lacks a prediction is dropped for all
(paired fairness), which also makes rel-MAE exact.

Causality: predictions read only observations <= origin (models.predict) and
each fold's MASE scale (mean one-step naive error over consecutive observed
pairs <= origin) is computed from pre-origin data only.
"""

import datetime as dt
import math
import statistics
from bisect import bisect_right
from dataclasses import dataclass

from . import models

HORIZONS = (1, 7, 14, 30)
ORIGIN_SPACING_DAYS = 30
MAX_ORIGINS = 12
MIN_OBS_TOTAL = 30
MIN_OBS_PRIOR_90D = 10
APPROVAL_MIN_POINTS = 30


@dataclass(frozen=True)
class Prediction:
    model: str
    grain: str
    commodity_id: int
    state_id: int
    mandi_id: int
    district_id: int
    origin_date: dt.date
    horizon_days: int
    target_date: dt.date
    y_pred: float
    y_actual: float


def eligible_origins(series):
    """The last MAX_ORIGINS eligible rolling origins for one series."""
    if len(series) < MIN_OBS_TOTAL:
        return []
    dates = [d for d, _ in series]
    first = dates[0]
    last = dates[-1]
    eligible = []
    k = 0
    while True:
        origin = first + dt.timedelta(days=ORIGIN_SPACING_DAYS * k)
        k += 1
        if origin > last:
            break
        n_total = bisect_right(dates, origin)
        if n_total < MIN_OBS_TOTAL:
            continue
        cutoff = origin - dt.timedelta(days=90)
        n_prior = n_total - bisect_right(dates, cutoff)
        if n_prior >= MIN_OBS_PRIOR_90D:
            eligible.append(origin)
    return eligible[-MAX_ORIGINS:]


def _fold_scale(series, origin):
    """Mean one-step naive error over consecutive observed pairs <= origin."""
    diffs = []
    for i in range(1, len(series)):
        d = series[i][0]
        if d > origin:
            break
        diffs.append(abs(series[i][1] - series[i - 1][1]))
    if not diffs:
        return None
    return statistics.fmean(diffs)


def collect(series):
    """Run one series through the walk.

    Returns (points, preds, scales):
      points — [(origin, horizon, target, actual)] where an exact-date actual
               exists and every model predicts;
      preds  — {(origin, horizon): {model: y_pred}};
      scales — {origin: fold MASE scale} for origins with a computable scale.
    """
    price = dict(series)
    scales = {}
    points = []
    preds = {}
    for origin in eligible_origins(series):
        scale = _fold_scale(series, origin)
        if scale is not None:
            scales[origin] = scale
        for horizon in HORIZONS:
            target = origin + dt.timedelta(days=horizon)
            actual = price.get(target)
            if actual is None:
                continue
            per_model = {m: models.predict(m, series, origin, horizon)
                         for m in models.MODELS}
            if any(v is None for v in per_model.values()):
                continue
            preds[(origin, horizon)] = per_model
            points.append((origin, horizon, target, actual))
    return points, preds, scales


def evaluate(points, preds, scales):
    """Metrics per (model, horizon) over the shared points.

    Returns {(model, horizon): stats-dict}. stats keys: n_folds, n_points,
    mae, rmse, wape, mase, rel_mae_naive, rel_mae_seasonal, beats_naive,
    beats_seasonal_naive, approved. All models share the point set, so the
    relative metrics are exact comparisons, not approximations.
    """
    out = {}
    for horizon in HORIZONS:
        hpts = [(o, a, scales.get(o)) for (o, h, _t, a) in points
                if h == horizon]
        if not hpts:
            continue
        base_mae = {}
        for m in models.MODELS:
            base_mae[m] = statistics.fmean(
                abs(preds[(o, horizon)][m] - a) for (o, a, _s) in hpts)
        for m in models.MODELS:
            errs = [preds[(o, horizon)][m] - a for (o, a, _s) in hpts]
            abs_errs = [abs(e) for e in errs]
            mae = base_mae[m]
            sum_actual = sum(a for (_o, a, _s) in hpts)
            fold_scales = [s for (_o, _a, s) in hpts if s is not None]
            mean_scale = statistics.fmean(fold_scales) if fold_scales else None
            rel_naive = (mae / base_mae["naive"]
                         if base_mae["naive"] > 0 else None)
            rel_seasonal = (mae / base_mae["seasonal_naive"]
                            if base_mae["seasonal_naive"] > 0 else None)
            out[(m, horizon)] = {
                "n_folds": len({o for (o, _a, _s) in hpts}),
                "n_points": len(hpts),
                "mae": mae,
                "rmse": math.sqrt(statistics.fmean(e * e for e in errs)),
                "wape": (sum(abs_errs) / sum_actual if sum_actual > 0
                         else None),
                "mase": (mae / mean_scale
                         if mean_scale not in (None, 0) else None),
                "rel_mae_naive": rel_naive,
                "rel_mae_seasonal": rel_seasonal,
                "beats_naive": rel_naive is not None and rel_naive < 1.0,
                "beats_seasonal_naive": (rel_seasonal is not None
                                         and rel_seasonal < 1.0),
                "approved": False,
            }
            stats = out[(m, horizon)]
            stats["approved"] = (
                stats["beats_naive"] and stats["beats_seasonal_naive"]
                and stats["n_points"] >= APPROVAL_MIN_POINTS)
    return out


def predictions_from(points, preds, *, grain, commodity_id, state_id,
                     mandi_id=0, district_id=0):
    """Flatten shared points/preds into Prediction rows (all models)."""
    return [
        Prediction(model=m, grain=grain, commodity_id=commodity_id,
                   state_id=state_id, mandi_id=mandi_id,
                   district_id=district_id, origin_date=o,
                   horizon_days=h, target_date=t, y_pred=preds[(o, h)][m],
                   y_actual=a)
        for (o, h, t, a) in points for m in models.MODELS]


def run_series(series, *, grain, commodity_id, state_id, mandi_id=0,
               district_id=0):
    """Backtest one series; returns (predictions, stats)."""
    points, preds, scales = collect(series)
    stats = evaluate(points, preds, scales)
    predictions = predictions_from(points, preds, grain=grain,
                                   commodity_id=commodity_id,
                                   state_id=state_id, mandi_id=mandi_id,
                                   district_id=district_id)
    return predictions, stats
