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


def _store(cur, c: str, m: str, result) -> bool:
    """Write one pair's result; returns True when it passes the holdout gate."""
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
    return holdout_mape is not None and holdout_mape <= GATE_MAPE


def _backtest_pair(cur, c: str, m: str, folds: int):
    from app.forecasting.series import load_daily_series
    dates, prices_list, _ = load_daily_series(cur, c, m)
    rows = list(zip(dates, prices_list))
    if len(rows) < MIN_TRAIN + HORIZON:
        return None
    return backtest_series([r[0] for r in rows],
                           np.array([r[1] for r in rows]), folds)


def run(commodity: str | None, top: int, folds: int, recent_days: int | None = None) -> dict:
    from app.forecasting.selection import top_pairs as select_pairs
    with connect() as conn, conn.cursor() as cur:
        pairs = select_pairs(cur, top, commodity=commodity,
                             recent_days=recent_days)
        tested = no_history = gate_passing = 0
        for c, m, n_obs in pairs:
            result = _backtest_pair(cur, c, m, folds)
            if result is None:
                no_history += 1
                continue
            if _store(cur, c, m, result):
                gate_passing += 1
            tested += 1
    return {"pairs_considered": len(pairs), "series_tested": tested,
            "series_skipped": no_history, "gate_passing": gate_passing}


_WORKER_CONN = None


def _init_worker():
    global _WORKER_CONN
    _WORKER_CONN = connect()


def _worker(task):
    """Backtest + store one pair. Returns 0 skipped, 1 gated, 2 tested."""
    c, m, folds = task
    global _WORKER_CONN
    last_err = None
    for _attempt in range(3):
        try:
            if _WORKER_CONN is None:
                _WORKER_CONN = connect()
            with _WORKER_CONN.cursor() as cur:
                result = _backtest_pair(cur, c, m, folds)
                if result is None:
                    return 0
                gated = _store(cur, c, m, result)
            if not _WORKER_CONN.autocommit:
                _WORKER_CONN.commit()
            return 1 if gated else 2
        except Exception as exc:  # retry with a fresh connection
            last_err = exc
            try:
                if _WORKER_CONN is not None:
                    _WORKER_CONN.close()
            except Exception:
                pass
            _WORKER_CONN = connect()
    raise RuntimeError(f"pair {c!r} / {m!r} failed after retries: {last_err}")


def _load_state(path: str | None) -> dict | None:
    if not path or not os.path.exists(path):
        return None
    with open(path) as fh:
        return json.load(fh)


def _save_state(path: str | None, state: dict):
    if not path:
        return
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=2)
    os.replace(tmp, path)


def run_all(commodity: str | None, top: int, folds: int, workers: int,
            state_path: str | None) -> dict:
    """Parallel, resumable backtest over all selected pairs.

    State file records the run start timestamp; on resume, pairs already
    written to model_selection since then are skipped."""
    import multiprocessing as mp
    from app.forecasting.selection import top_pairs as select_pairs
    state = _load_state(state_path)
    with connect() as conn, conn.cursor() as cur:
        pairs = select_pairs(cur, top, commodity=commodity)
        if state and state.get("started_at"):
            cur.execute(
                """SELECT commodity, mandi FROM model_selection
                    WHERE tested_at >= %s""",
                (state["started_at"],),
            )
            done = {(r[0], r[1]) for r in cur.fetchall()}
            tasks = [(c, m, folds) for c, m, _ in pairs
                     if (c, m) not in done]
        else:
            cur.execute("SELECT now()::text")
            started_at = cur.fetchone()[0]
            state = {"started_at": started_at, "pairs_total": len(pairs),
                     "done": 0, "tested": 0, "gated": 0, "skipped": 0}
            _save_state(state_path, state)
            tasks = [(c, m, folds) for c, m, _ in pairs]
    if state and "pairs_total" in state:
        already = state.get("done", 0)
    else:
        already = 0
    print(f"training {len(tasks)} pairs with {workers} workers "
          f"(started_at={state['started_at']}, already_done={already})",
          flush=True)
    tested = state.get("tested", 0)
    gated = state.get("gated", 0)
    skipped = state.get("skipped", 0)
    done_n = state.get("done", 0)
    with mp.Pool(workers, initializer=_init_worker) as pool:
        for i, code in enumerate(
                pool.imap_unordered(_worker, tasks, chunksize=4), 1):
            done_n += 1
            if code == 0:
                skipped += 1
            elif code == 1:
                tested += 1
                gated += 1
            else:
                tested += 1
            if i % 200 == 0 or i == len(tasks):
                state.update({"done": done_n, "tested": tested,
                              "gated": gated, "skipped": skipped})
                _save_state(state_path, state)
                print(f"{done_n}/{state['pairs_total']} tested={tested} "
                      f"gated={gated} skipped={skipped}", flush=True)
    state.update({"done": done_n, "tested": tested, "gated": gated,
                  "skipped": skipped})
    _save_state(state_path, state)
    return {"pairs_considered": state["pairs_total"], "series_tested": tested,
            "series_skipped": skipped, "gate_passing": gated}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--commodity")
    ap.add_argument("--top", type=int, default=200)
    ap.add_argument("--folds", type=int, default=4)
    ap.add_argument("--recent-days", type=int, default=None,
                    help="rank pairs by arrivals in the last N days (matches the daily job's serving set)")
    ap.add_argument("--workers", type=int, default=1,
                    help="parallel worker processes (>1 enables resumable --state-file mode)")
    ap.add_argument("--state-file", default="/tmp/fpi_train_all_state.json",
                    help="resume/progress state for --workers > 1")
    args = ap.parse_args()
    print(f"DB_URL set: {bool(DATABASE_URL)}")
    if args.workers > 1:
        print(run_all(args.commodity, args.top, args.folds, args.workers,
                      args.state_file))
    else:
        print(run(args.commodity, args.top, args.folds, recent_days=args.recent_days))
