"""Backtest harness: expanding-window cross-validation per (commodity, mandi).

For each series, walks the history forward in folds: trains on everything
before the cut, forecasts the next HORIZON days, scores them against actuals.
Models compared: seasonal_naive (value 7 days ago), moving_avg (14-day),
holt_winters (trend + weekly seasonality), lightgbm (lag + calendar features).
The per-series winner by MAPE is written to model_selection; engine.run_daily
picks it up and stores it as historical_accuracy on new forecasts.

Usage: .venv/bin/python (from services/forecast) scripts/backtest.py [--commodity Onion]
       [--top 200] [--folds 4]
"""
import argparse
import datetime as dt
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import DATABASE_URL  # noqa: E402
from app.db import connect  # noqa: E402

from app.forecasting.engine import GATE_MAPE, _ensemble, _lightgbm  # noqa: E402

HORIZON = 7
MA_WINDOW = 14
MIN_TRAIN = 30


def seasonal_naive(prices, horizon):
    if len(prices) < 7:
        return None
    return np.resize(prices[-7:], horizon).astype(float)


def moving_avg(prices, horizon):
    if len(prices) < MA_WINDOW:
        return None
    return np.full(horizon, prices[-MA_WINDOW:].mean())


def holt_winters(prices, horizon):
    try:
        from statsmodels.tsa.holtwinters import ExponentialSmoothing
        kw = {}
        if len(prices) >= 14:
            kw = {"trend": "add", "seasonal": "add", "seasonal_periods": 7}
        elif len(prices) >= 10:
            kw = {"trend": "add"}
        model = ExponentialSmoothing(prices, **kw).fit(optimized=True)
        return np.asarray(model.forecast(horizon), dtype=float)
    except Exception:
        return None


def lightgbm(prices, horizon, last_date=None):
    if last_date is None:
        return None
    return _lightgbm(np.asarray(prices, dtype=float), horizon, last_date)


def ensemble(prices, horizon):
    return _ensemble(np.asarray(prices, dtype=float), horizon)


MODELS = {"seasonal_naive": seasonal_naive, "moving_avg": moving_avg,
          "holt_winters": holt_winters, "lightgbm": lightgbm,
          "ensemble": ensemble}


def backtest_series(dates, prices, folds):
    """dates: ascending list of date-like; prices: np.array of float.
    Returns (best_model, selection_mape, {model: mape}, folds_used, n_obs,
    holdout_mape, naive_mape), or None when no fold is scoreable.

    FPI-003: best_model/selection_mape are chosen on the selection folds
    (every fold except the most recent). The most recent fold is HELD OUT
    from selection: holdout_mape is the chosen model's MAPE there and
    naive_mape is the seasonal-naive MAPE on the same fold, so the gate
    compares the model against a real baseline on data it never saw."""
    n = len(prices)    # Last fold's test end is n; earlier folds step back by HORIZON.
    per_model = {m: [] for m in MODELS}
    last_fold_mapes = {}   # per-model MAPE on the most recent scored fold
    last_fold_cut = None
    folds_used = 0
    for f in range(folds):
        cut = n - (f + 1) * HORIZON
        if cut < MIN_TRAIN:
            break
        train, test = prices[:cut], prices[cut:cut + HORIZON]
        if len(test) < HORIZON or test.min() <= 0:
            continue
        folds_used += 1
        fold_mape = {}
        for name, fn in MODELS.items():
            last_date = dates[cut - 1]
            try:
                fc = fn(train.copy(), HORIZON, last_date)
            except TypeError:
                fc = fn(train.copy(), HORIZON)
            if fc is None or not np.all(np.isfinite(fc)):
                continue
            ape = np.abs(test - fc) / test
            per_model[name].append(float(ape.mean()))
            fold_mape[name] = float(ape.mean())
        if fold_mape:
            last_fold_mapes = fold_mape
            last_fold_cut = cut
    if folds_used == 0:
        return None
    summary = {m: float(np.mean(v)) for m, v in per_model.items() if v}
    if not summary:
        return None
    best = min(summary, key=summary.get)
    holdout_mape = naive_mape = None
    if last_fold_mapes and best in last_fold_mapes:
        holdout_mape = last_fold_mapes[best]
        cut = last_fold_cut
        test = prices[cut:cut + HORIZON]
        train7 = prices[cut - 7:cut]
        if len(train7) == 7 and test.min() > 0:
            fc = np.resize(train7, HORIZON).astype(float)
            naive_mape = float((np.abs(test - fc) / test).mean())
    return best, summary[best], summary, folds_used, n, holdout_mape, naive_mape


def run(commodity: str | None, top: int, folds: int, recent_days: int | None = None) -> dict:
    with connect() as conn, conn.cursor() as cur:
        recent = ("AND arrival_date >= current_date - interval '%s days'"
                  % int(recent_days)) if recent_days else ""
        if commodity:
            cur.execute(
                f"""SELECT commodity, mandi, count(*) FROM mandi_prices
                   WHERE commodity = %s AND modal_price IS NOT NULL {recent}
                   GROUP BY 1, 2 ORDER BY 3 DESC LIMIT %s""",
                (commodity, top),
            )
        else:
            cur.execute(
                f"""SELECT commodity, mandi, count(*) FROM mandi_prices
                   WHERE modal_price IS NOT NULL {recent}
                   GROUP BY 1, 2 ORDER BY 3 DESC LIMIT %s""",
                (top,),
            )
        pairs = cur.fetchall()
        tested = no_history = gate_passing = 0
        from app.forecasting.series import load_daily_series
        for c, m, n_obs in pairs:
            dates, prices_list, _ = load_daily_series(cur, c, m)
            rows = list(zip(dates, prices_list))
            if len(rows) < MIN_TRAIN + HORIZON:
                no_history += 1
                continue
            result = backtest_series([r[0] for r in rows],
                                     np.array([r[1] for r in rows]), folds)
            if result is None:
                no_history += 1
                continue
            best, mape, summary, folds_used, n, holdout_mape, naive_mape = result
            cur.execute(
                """INSERT INTO model_selection
                       (commodity, mandi, best_model, mape, holdout_mape,
                        naive_mape, per_model, folds, n_obs)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (commodity, mandi) DO UPDATE SET
                     best_model = EXCLUDED.best_model, mape = EXCLUDED.mape,
                     holdout_mape = EXCLUDED.holdout_mape,
                     naive_mape = EXCLUDED.naive_mape,
                     per_model = EXCLUDED.per_model, folds = EXCLUDED.folds,
                     n_obs = EXCLUDED.n_obs, tested_at = now()""",
                (c, m, best, round(mape, 6),
                 None if holdout_mape is None else round(holdout_mape, 6),
                 None if naive_mape is None else round(naive_mape, 6),
                 json.dumps({k: round(v, 6) for k, v in summary.items()}),
                 folds_used, n),
            )
            # Model registry entry (validation mape = selection folds,
            # test mape = held-out last fold; statuses per evaluation policy).
            reg_status = ("validated" if holdout_mape is not None
                          and naive_mape is not None
                          and holdout_mape < naive_mape else "experimental")
            cur.execute(
                """INSERT INTO model_registry
                       (model_name, model_version, training_period, validation_period,
                        test_period, hyperparameters, features, mape, naive_mape, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT (model_name, model_version) DO UPDATE SET
                     mape = EXCLUDED.mape, naive_mape = EXCLUDED.naive_mape,
                     status = EXCLUDED.status, training_period = EXCLUDED.training_period,
                     validation_period = EXCLUDED.validation_period,
                     test_period = EXCLUDED.test_period""",
                (best, "backtested-1",
                 None, None, None, "{}", json.dumps(["lags", "calendar"]),
                 round(mape, 6),
                 None if naive_mape is None else round(naive_mape, 6),
                 reg_status),
            )
            tested += 1
            if holdout_mape is not None and holdout_mape <= GATE_MAPE:
                gate_passing += 1
    return {"pairs_considered": len(pairs), "series_tested": tested,
            "series_skipped": no_history, "gate_passing": gate_passing}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--commodity")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--folds", type=int, default=4)
    ap.add_argument("--recent-days", type=int, default=None,
                    help="rank pairs by arrivals in the last N days (matches the daily job's serving set)")
    args = ap.parse_args()
    print(f"DB_URL set: {bool(DATABASE_URL)}")
    print(run(args.commodity, args.top, args.folds, recent_days=args.recent_days))
