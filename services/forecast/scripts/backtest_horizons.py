"""Per-horizon backtest (FPI-002 phase B1): honest accuracy beyond 7 days.

Extends scripts/backtest.py's expanding-window walk-forward to a 14-day test
window, scoring each fold per horizon day, then aggregating into buckets:

    1-3   short   (crop-view "days" of 1..3)
    4-7   week    (matches the historical 7-day product)
    8-14  beyond  (horizons the old backtest never measured)

Results land in `horizon_selection` per (commodity, mandi, bucket): the best
model, its bucket MAPE and every model's score in `per_model` (jsonb). The
crop-view confidence labels (§3.4) read this table. 15-30 days stays
"not yet measured" by design — this script does not pretend otherwise.

Run:  DATABASE_URL=... python scripts/backtest_horizons.py [--limit N] [--states S1,S2]
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import DATABASE_URL  # noqa: E402
from app.db import connect  # noqa: E402
from app.forecasting import engine  # noqa: E402

MAX_HORIZON = 14          # honest measurement ceiling (ticket §3.3/§3.4)
TEST_WINDOW = MAX_HORIZON
FOLDS = 4                 # expanding-window folds per series
MIN_TRAIN = max(engine.MIN_HISTORY, 30)
BUCKETS = [("1-3", 1, 3), ("4-7", 4, 7), ("8-14", 8, 14)]
MODELS = ["holt_winters", "seasonal_naive", "moving_avg", "ensemble"]


def _bucket_mape(bucket, per_day_ape):
    lo, hi = bucket[1], bucket[2]
    vals = [a for h in range(lo, hi + 1) for a in per_day_ape.get(h, [])]
    return sum(vals) / len(vals) if vals else None


def backtest_series(series) -> dict[str, dict] | None:
    """Walk forward FOLDS times; return {bucket: {model: mape}} or None."""
    if len(series) < MIN_TRAIN + TEST_WINDOW:
        return None
    per_day: dict[int, dict[str, list[float]]] = {h: {} for h in range(1, MAX_HORIZON + 1)}
    folds = 0
    for f in range(FOLDS):
        cut = len(series) - (FOLDS - f) * TEST_WINDOW
        if cut < MIN_TRAIN:
            continue
        train = series[:cut]
        actuals = [float(p) for _, p in series[cut:cut + TEST_WINDOW]]
        folds += 1
        for model in MODELS:
            try:
                fcs = engine.forecast_series(
                    train, MAX_HORIZON, None if model == "holt_winters" else model
                )
            except Exception:
                continue
            for row in fcs:
                h = row["horizon_days"]
                if actuals[h - 1] > 0:
                    ape = abs(row["forecast_price"] - actuals[h - 1]) / actuals[h - 1]
                    per_day[h].setdefault(model, []).append(ape)
    if folds == 0:
        return None
    out = {}
    for name, lo, hi in BUCKETS:
        per_model = {}
        for model in MODELS:
            vals = [a for h in range(lo, hi + 1) for a in per_day[h].get(model, [])]
            if vals:
                per_model[model] = sum(vals) / len(vals)
        if per_model:
            best = min(per_model, key=per_model.get)
            out[name] = {"best_model": best, "mape": per_model[best], "per_model": per_model}
    return out or None


def run(conn, states: list[str] | None = None, limit: int | None = None) -> dict:
    with conn.cursor() as cur:
        q = ("SELECT DISTINCT commodity AS commodity, mandi AS mandi "
             "FROM mandi_prices WHERE modal_price IS NOT NULL")
        args = []
        if states:
            q += " AND state = ANY(%s)"
            args.append(states)
        q += " ORDER BY 1, 2"
        if limit:
            q += " LIMIT %s"
            args.append(limit)
        cur.execute(q, args)
        pairs = cur.fetchall()

    stored = skipped = 0
    for commodity, mandi in pairs:
        series = engine.load_series(conn, commodity, mandi)
        result = backtest_series(series)
        if not result:
            skipped += 1
            continue
        with conn.cursor() as cur:
            n_obs = len(series)
            for bucket, r in result.items():
                cur.execute(
                    """INSERT INTO horizon_selection
                           (commodity, mandi, horizon_bucket, best_model,
                            mape, per_model, folds, n_obs)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (commodity, mandi, horizon_bucket)
                       DO UPDATE SET best_model = EXCLUDED.best_model,
                           mape = EXCLUDED.mape, per_model = EXCLUDED.per_model,
                           folds = EXCLUDED.folds, n_obs = EXCLUDED.n_obs,
                           tested_at = now()""",
                    (commodity, mandi, bucket, r["best_model"],
                     round(r["mape"], 4), json.dumps(r["per_model"]),
                     FOLDS, n_obs),
                )
        stored += 1
    return {"pairs_tested": len(pairs), "pairs_scored": stored,
            "pairs_skipped": skipped, "max_horizon": MAX_HORIZON, "folds": FOLDS}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--states", default=None, help="comma-separated state filter")
    args = ap.parse_args()
    states = [s.strip() for s in args.states.split(",")] if args.states else None
    conn = connect()
    try:
        print(run(conn, states=states, limit=args.limit))
    finally:
        conn.close()
