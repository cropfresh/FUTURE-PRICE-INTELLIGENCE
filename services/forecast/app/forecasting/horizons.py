"""Seven direct per-horizon models (epic-horizon-engine, story 3.1).

Serves exactly (7, 14, 30, 60, 90, 120, 180) days. Each horizon trains its
own direct LightGBM regressor whose target is the price observed at the exact
date origin + h; no horizon's model ever consumes another horizon's
prediction (REQ-22, no chaining). Every feature is a function of the series
prefix dated <= origin and the origin date itself (INV-2): build_features
refuses any input row dated after the origin instead of dropping it, so a
planted future observation fails the run.

Pure module: no database access. Callers load series (ascending dates) and
pass filtered prefixes; the engine filters again defensively, but
build_features itself treats a future-dated row as a leakage failure.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
import statistics

import lightgbm as lgb
import numpy as np

SUPPORTED_HORIZONS = (7, 14, 30, 60, 90, 120, 180)

# REQ-23: every served pair carries an ordered P10/P50/P90 band; the quantile
# heads are LightGBM's quantile objective at these alphas (model-portfolio.md
# section 2).
QUANTILE_ALPHAS = (0.10, 0.50, 0.90)

# model-portfolio.md section 3: minimum history 90 daily observations.
MIN_SERIES_OBS = 90
MIN_TRAIN_ROWS = 30

# Daily feature block (model-portfolio.md section 2): price lags in days,
# trailing calendar windows for mean/volatility.
LAGS = (1, 3, 7, 14, 28)
ROLLS = (7, 30)
LAG_LOOKBACK_DAYS = 7

SEED = 42
LGBM_PARAMS = dict(
    n_estimators=120,
    learning_rate=0.05,
    num_leaves=15,
    min_child_samples=10,
    random_state=SEED,
    verbose=-1,
)

CALENDAR_FEATURES = ("sin_dow", "cos_dow", "sin_doy", "cos_doy", "month_idx")
FEATURE_NAMES = (
    ["last_price", "days_since_last_obs", "obs_30d", "momentum_30d",
     "volatility_cv_30d"]
    + [f"lag_{k}d" for k in LAGS]
    + [f"roll_mean_{w}d" for w in ROLLS]
    + [f"roll_std_{w}d" for w in ROLLS]
    + list(CALENDAR_FEATURES)
)


class UnsupportedHorizon(ValueError):
    """A horizon outside the seven served ones (REQ-21)."""

    def __init__(self, horizon):
        self.horizon = horizon
        super().__init__(
            f"unsupported horizon {horizon} days; the engine serves exactly "
            + ", ".join(str(h) for h in SUPPORTED_HORIZONS)
            + " days")


def require_horizon(horizon) -> int:
    """Return the horizon when supported; refuse any other (REQ-21)."""
    if horizon not in SUPPORTED_HORIZONS:
        raise UnsupportedHorizon(horizon)
    return int(horizon)


class LeakageError(RuntimeError):
    """An observation dated after its origin reached a feature (INV-2)."""


class InsufficientHistory(ValueError):
    """The series cannot train a direct model at this horizon."""


def series_until(dates, prices, as_of):
    """(dates, prices) restricted to date <= as_of (input ascending)."""
    i = bisect.bisect_right(dates, as_of)
    return dates[:i], prices[:i]


def _check_ascending(dates):
    if any(b < a for a, b in zip(dates, dates[1:])):
        raise ValueError("series dates must be sorted ascending")


def _price_at_or_before(dates, prices, day, lookback_days):
    """Last price with date <= day, or None when older than the lookback."""
    i = bisect.bisect_right(dates, day)
    if i == 0 or (day - dates[i - 1]).days > lookback_days:
        return None
    return prices[i - 1]


def _window_values(dates, prices, origin, window_days):
    lo = bisect.bisect_right(dates, origin - dt.timedelta(days=window_days))
    hi = bisect.bisect_right(dates, origin)
    return prices[lo:hi]


def _harmonics(origin):
    dow = origin.weekday()
    doy = origin.timetuple().tm_yday
    ang_dow, ang_doy = 2 * math.pi * dow / 7.0, 2 * math.pi * doy / 365.25
    return (math.sin(ang_dow), math.cos(ang_dow),
            math.sin(ang_doy), math.cos(ang_doy), float(origin.month))


def build_features(dates, prices, origin) -> dict[str, float]:
    """Feature dict at `origin` from the series prefix dated <= origin.

    The caller must pass an ascending, already-filtered prefix (HorizonEngine
    validates once): any observation dated after the origin raises
    LeakageError (fail the run, never silently drop — INV-2).
    """
    if dates and dates[-1] > origin:
        raise LeakageError(
            f"observation {dates[-1]} is after origin {origin}; every "
            "feature must be built from observations on or before the origin")
    if not dates:
        return {name: float("nan") for name in FEATURE_NAMES}

    last_price = float(prices[-1])
    feats: dict[str, float] = {
        "last_price": last_price,
        "days_since_last_obs": float((origin - dates[-1]).days),
    }
    roll30 = _window_values(dates, prices, origin, 30)
    feats["obs_30d"] = float(len(roll30))
    mean30 = math.fsum(roll30) / len(roll30) if roll30 else None
    std30 = statistics.stdev(roll30) if len(roll30) > 1 else None
    feats["momentum_30d"] = (last_price / mean30 - 1.0
                             if mean30 else float("nan"))
    feats["volatility_cv_30d"] = (std30 / mean30
                                  if std30 is not None and mean30
                                  else float("nan"))
    for k in LAGS:
        lag = _price_at_or_before(dates, prices,
                                  origin - dt.timedelta(days=k),
                                  LAG_LOOKBACK_DAYS)
        feats[f"lag_{k}d"] = float("nan") if lag is None else float(lag)
    for w in ROLLS:
        vals = _window_values(dates, prices, origin, w)
        feats[f"roll_mean_{w}d"] = (math.fsum(vals) / len(vals)
                                    if vals else float("nan"))
        feats[f"roll_std_{w}d"] = (statistics.stdev(vals)
                                   if len(vals) > 1 else float("nan"))
    for name, value in zip(CALENDAR_FEATURES, _harmonics(origin)):
        feats[name] = value
    return {name: feats[name] for name in FEATURE_NAMES}


def feature_row(dates, prices, origin) -> list[float]:
    feats = build_features(dates, prices, origin)
    return [feats[name] for name in FEATURE_NAMES]


def direct_training_rows(dates, prices, horizon):
    """(feature_rows, targets) for one horizon's direct model.

    Each row at origin t is paired with the exact observation at t + horizon:
    its own lead, never another horizon's prediction (REQ-22). Targets are
    (t, target_date, price) so the lead can be verified by callers and tests.
    """
    require_horizon(horizon)
    by_date = dict(zip(dates, prices))
    rows, targets = [], []
    for i, t in enumerate(dates):
        target = by_date.get(t + dt.timedelta(days=horizon))
        if target is None:
            continue
        rows.append(feature_row(dates[:i + 1], prices[:i + 1], t))
        targets.append((t, t + dt.timedelta(days=horizon), float(target)))
    return rows, targets


class HorizonEngine:
    """One direct model for one horizon: target = price at origin + h.

    Alongside the point model, fit() trains three sibling quantile heads
    (P10/P50/P90) on the same direct rows (REQ-23); P50 is the point of the
    served band while the point model keeps its story-3.1 behaviour.
    """

    def __init__(self, horizon: int):
        self.horizon = require_horizon(horizon)
        self.model: lgb.LGBMRegressor | None = None
        self.quantile_models: dict[float, lgb.LGBMRegressor] = {}
        self.n_train_rows = 0

    def fit(self, dates, prices, origin=None):
        """Train this horizon's direct model.

        `origin` (a fold's origin) closes the training window: rows dated
        after it are excluded here, so no training observation can cross the
        fold origin (REQ-20). Training rows are every date t in the prefix
        with an exact observation at t + horizon; the target is that
        observation — never another model's output (REQ-22). A target dated
        after `origin` never enters: t itself is restricted to <= origin and
        the exact lookup uses only dates in the prefix.
        """
        if origin is not None:
            dates, prices = series_until(dates, prices, origin)
        _check_ascending(dates)
        if len(dates) < MIN_SERIES_OBS:
            raise InsufficientHistory(
                f"series has {len(dates)} observations, needs >= "
                f"{MIN_SERIES_OBS}")
        rows, lead_targets = direct_training_rows(dates, prices,
                                                  self.horizon)
        targets = [price for _, _, price in lead_targets]
        if len(rows) < MIN_TRAIN_ROWS:
            raise InsufficientHistory(
                f"horizon {self.horizon}d has {len(rows)} direct training "
                f"rows, needs >= {MIN_TRAIN_ROWS}")
        x = np.asarray(rows, dtype=float)
        y = np.asarray(targets, dtype=float)
        self.model = lgb.LGBMRegressor(**LGBM_PARAMS)
        self.model.fit(x, y)
        self.quantile_models = {}
        for alpha in QUANTILE_ALPHAS:
            qmodel = lgb.LGBMRegressor(
                **{**LGBM_PARAMS, "objective": "quantile", "alpha": alpha})
            qmodel.fit(x, y)
            self.quantile_models[alpha] = qmodel
        self.n_train_rows = len(rows)
        return self

    def predict(self, dates, prices, origin):
        """Forecast the price at origin + horizon from the prefix <= origin."""
        if self.model is None:
            raise RuntimeError("fit() required before predict()")
        _check_ascending(dates)
        prefix_d, prefix_p = series_until(dates, prices, origin)
        row = np.asarray([feature_row(prefix_d, prefix_p, origin)],
                         dtype=float)
        return float(self.model.predict(row)[0])

    def predict_quantiles(self, dates, prices, origin):
        """(P10, P50, P90) at origin + horizon from the prefix <= origin."""
        if not self.quantile_models:
            raise RuntimeError("fit() required before predict_quantiles()")
        _check_ascending(dates)
        prefix_d, prefix_p = series_until(dates, prices, origin)
        row = np.asarray([feature_row(prefix_d, prefix_p, origin)],
                         dtype=float)
        return tuple(float(self.quantile_models[a].predict(row)[0])
                     for a in QUANTILE_ALPHAS)
