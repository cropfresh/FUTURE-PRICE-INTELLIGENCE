"""Database I/O for Phase 3 backtests.

Reads modelling series from public.daily_mandi_price_aggregates (the Phase 1
foundation; duplicates already median-resolved upstream) and writes runs,
predictions and metrics into the backtests schema idempotently (upsert on
run_tag / primary keys). Raw data in mandi_prices is never touched.
"""

import datetime as dt
from dataclasses import asdict
from pathlib import Path

from . import backtest, models

_REPO_ROOT = Path(__file__).resolve().parents[3]
DDL_PATH = _REPO_ROOT / "db" / "init" / "011_phase3_baselines.sql"

AGGREGATES = "public.daily_mandi_price_aggregates"


def ensure_schema(conn):
    """Apply the backtests DDL (idempotent)."""
    conn.execute(DDL_PATH.read_text())


def build_series(conn, commodity_id, state_id, grain, mandi_id=None):
    """Historical (date, modal_price) series for one modelling unit.

    grain='mandi' → that mandi's observed daily rows (with its district_id);
    grain='state' → daily mean of the reporting mandis' modal price, keyed to
    mandi_id=0 / district_id=0. Unobserved dates are absent — gaps stay gaps.
    """
    if grain == "mandi":
        rows = conn.execute(
            f"""SELECT price_date, modal_price, district_id
                FROM {AGGREGATES}
                WHERE commodity_id = %(c)s AND state_id = %(s)s
                  AND mandi_id = %(m)s AND modal_price IS NOT NULL
                ORDER BY price_date""",
            {"c": commodity_id, "s": state_id, "m": mandi_id},
        ).fetchall()
        if not rows:
            return None, None
        district_id = rows[0][2]
        if district_id is None:  # loud, mirrors the feature-build contract
            raise ValueError(
                f"mandi {mandi_id} has NULL district_id in aggregates")
        return [(d, float(p)) for d, p, _district in rows], district_id
    if grain == "state":
        rows = conn.execute(
            f"""SELECT price_date, avg(modal_price)
                FROM {AGGREGATES}
                WHERE commodity_id = %(c)s AND state_id = %(s)s
                  AND modal_price IS NOT NULL
                GROUP BY price_date ORDER BY price_date""",
            {"c": commodity_id, "s": state_id},
        ).fetchall()
        return ([(d, float(p)) for d, p in rows], 0) if rows else (None, None)
    raise ValueError(f"unknown grain {grain!r}")


def write_run(conn, *, run_tag, config, git_sha=None):
    """Insert or update the run header; returns its run_id."""
    row = conn.execute(
        """INSERT INTO backtests.backtest_runs
               (run_tag, model_version, feature_version, git_sha, config)
           VALUES (%(run_tag)s, %(model_version)s, %(feature_version)s,
                   %(git_sha)s, %(config)s)
           ON CONFLICT (run_tag) DO UPDATE SET
               model_version = EXCLUDED.model_version,
               feature_version = EXCLUDED.feature_version,
               git_sha = EXCLUDED.git_sha,
               config = EXCLUDED.config
           RETURNING run_id""",
        {"run_tag": run_tag, "model_version": models.MODEL_VERSION,
         "feature_version": config["feature_version"], "git_sha": git_sha,
         "config": _json(config)},
    ).fetchone()
    return row[0]


def _json(value):
    import json
    return json.dumps(value, sort_keys=True, default=str)


def write_predictions(conn, run_id, predictions):
    with conn.cursor() as cur:
        cur.executemany(
        """INSERT INTO backtests.baseline_predictions
               (run_id, model, grain, commodity_id, state_id, mandi_id,
                district_id, origin_date, horizon_days, target_date,
                y_pred, y_actual)
           VALUES (%(run_id)s, %(model)s, %(grain)s, %(commodity_id)s,
                   %(state_id)s, %(mandi_id)s, %(district_id)s,
                   %(origin_date)s, %(horizon_days)s, %(target_date)s,
                   %(y_pred)s, %(y_actual)s)
           ON CONFLICT (run_id, model, grain, commodity_id, state_id,
                        mandi_id, origin_date, horizon_days) DO UPDATE SET
               target_date = EXCLUDED.target_date,
                   y_pred = EXCLUDED.y_pred,
                   y_actual = EXCLUDED.y_actual""",
        [{**asdict(p), "origin_date": p.origin_date,
          "target_date": p.target_date, "run_id": run_id}
         for p in predictions],
    )


def write_metrics(conn, run_id, metric_rows):
    with conn.cursor() as cur:
        cur.executemany(
        """INSERT INTO backtests.baseline_metrics
               (run_id, model, grain, commodity_id, state_id, mandi_id,
                horizon_days, n_folds, n_points, mae, rmse, wape, mase,
                rel_mae_naive, rel_mae_seasonal, beats_naive,
                beats_seasonal_naive, approved)
           VALUES (%(run_id)s, %(model)s, %(grain)s, %(commodity_id)s,
                   %(state_id)s, %(mandi_id)s, %(horizon_days)s,
                   %(n_folds)s, %(n_points)s, %(mae)s, %(rmse)s, %(wape)s,
                   %(mase)s, %(rel_mae_naive)s, %(rel_mae_seasonal)s,
                   %(beats_naive)s, %(beats_seasonal_naive)s,
                   %(approved)s)
           ON CONFLICT (run_id, model, grain, commodity_id, state_id,
                        mandi_id, horizon_days) DO UPDATE SET
               n_folds = EXCLUDED.n_folds,
               n_points = EXCLUDED.n_points,
               mae = EXCLUDED.mae,
               rmse = EXCLUDED.rmse,
               wape = EXCLUDED.wape,
               mase = EXCLUDED.mase,
               rel_mae_naive = EXCLUDED.rel_mae_naive,
               rel_mae_seasonal = EXCLUDED.rel_mae_seasonal,
                beats_naive = EXCLUDED.beats_naive,
                beats_seasonal_naive = EXCLUDED.beats_seasonal_naive,
                approved = EXCLUDED.approved""",
        [{**row, "run_id": run_id} for row in metric_rows],
    )


def stats_to_rows(stats, *, grain, commodity_id, state_id, mandi_id=0):
    """Flatten {(model, horizon): stats} into metric rows for write_metrics."""
    return [{"model": m, "grain": grain, "commodity_id": commodity_id,
             "state_id": state_id, "mandi_id": mandi_id,
             "horizon_days": h, **values}
            for (m, h), values in sorted(stats.items())]


def default_run_tag():
    return f"{models.MODEL_VERSION}-{dt.datetime.now():%Y%m%dT%H%M%S}"
