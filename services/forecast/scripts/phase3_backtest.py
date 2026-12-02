#!/usr/bin/env python3
"""Phase 3 baseline backtest CLI.

Usage (from services/forecast):
  .venv/bin/python scripts/phase3_backtest.py                     # dry run
  .venv/bin/python scripts/phase3_backtest.py --commit            # persist
  .venv/bin/python scripts/phase3_backtest.py --commodity Ragi --grain state

Default scope: Ragi (Finger Millet), Tomato, Onion, Beans in Karnataka,
both grains (mandi + state), horizons 1/7/14/30, rolling origins per
baselines.backtest. Dry run prints the leaderboard; --commit persists
predictions/actuals/metrics/model version under a run tag.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import connect  # noqa: E402
from baselines import backtest, persist  # noqa: E402
from features.spec import FEATURE_VERSION  # noqa: E402

DEFAULT_COMMODITIES = ["Ragi (Finger Millet)", "Tomato", "Onion", "Beans"]
DEFAULT_STATE = "Karnataka"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve(conn, values, table, name_col, id_col):
    ids = []
    for v in values:
        row = conn.execute(
            f"""SELECT {id_col} FROM public.{table}
                WHERE {id_col}::text = %(v)s OR {name_col} = %(v)s
                   OR {name_col} ILIKE %(pat)s""",
            {"v": str(v), "pat": f"%{v}%"},
        ).fetchone()
        if row is None:
            raise ValueError(f"no {table} row for {v!r}")
        ids.append((row[0], str(v)))
    return ids


def _git_sha():
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT,
            capture_output=True, text=True, timeout=10,
            check=True).stdout.strip()
    except Exception:
        return None


def _fmt(x):
    return "-" if x is None else f"{x:.4f}"


def _print_leaderboard(title, stats, n_series, n_points):
    print(f"\n== {title} ==  ({n_series} series, {n_points} shared points)")
    print(f"{'model':<16}{'h':>4}{'MAE':>10}{'RMSE':>10}{'WAPE':>9}"
          f"{'MASE':>9}{'vs naive':>10}{'vs s-naive':>11}  verdict")
    for (model, horizon), s in sorted(stats.items(), key=lambda kv: kv[0][1]):
        print(f"{model:<16}{horizon:>4}{_fmt(s['mae']):>10}"
              f"{_fmt(s['rmse']):>10}{_fmt(s['wape']):>9}"
              f"{_fmt(s['mase']):>9}{_fmt(s['rel_mae_naive']):>10}"
              f"{_fmt(s['rel_mae_seasonal']):>11}  "
              f"{'APPROVE' if s['approved'] else 'reject'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--commodity", action="append", dest="commodities",
                    help="canonical name/id; repeatable (default: the 4 KA crops)")
    ap.add_argument("--state", default=DEFAULT_STATE)
    ap.add_argument("--grain", choices=("state", "mandi", "both"),
                    default="both")
    ap.add_argument("--run-tag", default=None,
                    help="run tag for --commit (default: model version + UTC ts)")
    ap.add_argument("--commit", action="store_true",
                    help="persist results (default: dry run)")
    args = ap.parse_args()
    commodities = args.commodities or DEFAULT_COMMODITIES
    grains = (["state"] if args.grain == "state" else
              ["mandi"] if args.grain == "mandi" else ["state", "mandi"])

    with connect() as conn:
        persist.ensure_schema(conn)
        com_ids = _resolve(conn, commodities, "commodity_master",
                           "commodity_name", "commodity_id")
        (state_id, _), = _resolve(conn, [args.state], "state_master",
                                  "state_name", "state_id")
        config = {
            "feature_version": FEATURE_VERSION,
            "grains": grains,
            "horizons": list(backtest.HORIZONS),
            "origin_spacing_days": backtest.ORIGIN_SPACING_DAYS,
            "max_origins": backtest.MAX_ORIGINS,
            "min_obs_total": backtest.MIN_OBS_TOTAL,
            "min_obs_prior_90d": backtest.MIN_OBS_PRIOR_90D,
            "approval_min_points": backtest.APPROVAL_MIN_POINTS,
            "ma_params": {m: list(p) for m, p in
                          sorted(backtest.models.MA_PARAMS.items())},
            "commodities": [c for _i, c in com_ids],
            "state": args.state,
        }
        all_predictions, all_metric_rows = [], []
        for commodity_id, commodity_name in com_ids:
            for grain in grains:
                if grain == "state":
                    series, _district = persist.build_series(
                        conn, commodity_id, state_id, "state")
                    if not series:
                        print(f"{commodity_name} / state: no data — skipped")
                        continue
                    preds, stats = backtest.run_series(
                        series, grain="state", commodity_id=commodity_id,
                        state_id=state_id)
                    all_predictions += preds
                    all_metric_rows += persist.stats_to_rows(
                        stats, grain="state", commodity_id=commodity_id,
                        state_id=state_id)
                    _print_leaderboard(f"{commodity_name} / Karnataka / state",
                                       stats, 1, sum(
                                           s["n_points"] for (m, _h), s in
                                           stats.items() if m == "naive"))
                else:
                    mandis = conn.execute(
                        """SELECT mandi_id FROM public.daily_mandi_price_aggregates
                           WHERE commodity_id = %(c)s AND state_id = %(s)s
                           GROUP BY mandi_id ORDER BY mandi_id""",
                        {"c": commodity_id, "s": state_id}).fetchall()
                    collected, per_mandi_rows, n_shared = [], [], 0
                    for (mandi_id,) in mandis:
                        series, district_id = persist.build_series(
                            conn, commodity_id, state_id, "mandi", mandi_id)
                        if not series:
                            continue
                        points, preds, scales = backtest.collect(series)
                        if not points:
                            continue
                        collected.append((points, preds, scales))
                        per_mandi_rows += persist.stats_to_rows(
                            backtest.evaluate(points, preds, scales),
                            grain="mandi", commodity_id=commodity_id,
                            state_id=state_id, mandi_id=mandi_id)
                    if not collected:
                        print(f"{commodity_name} / mandi: no scorable series — skipped")
                        continue
                    merged_pts = [pt for c in collected for pt in c[0]]
                    merged_preds = {k: v for c in collected
                                    for k, v in c[1].items()}
                    merged_scales = {k: v for c in collected
                                     for k, v in c[2].items()}
                    pooled_stats = backtest.evaluate(merged_pts, merged_preds,
                                                     merged_scales)
                    all_predictions += [
                        p for (points, preds, _s) in collected
                        for p in backtest.predictions_from(
                            points, preds, grain="mandi",
                            commodity_id=commodity_id, state_id=state_id)]
                    all_metric_rows += per_mandi_rows + persist.stats_to_rows(
                        pooled_stats, grain="mandi",
                        commodity_id=commodity_id, state_id=state_id,
                        mandi_id=0)
                    _print_leaderboard(
                        f"{commodity_name} / Karnataka / mandi (pooled over "
                        f"{len(collected)} mandis)", pooled_stats,
                        len(collected), len(merged_pts))

        print(f"\ntotal predictions: {len(all_predictions)}; "
              f"metric rows: {len(all_metric_rows)}")
        approved = [r for r in all_metric_rows if r["approved"]]
        print(f"approved (model, grain, mandi, horizon) rows: {len(approved)}")
        for r in approved:
            print(f"  {r['model']} {r['grain']} mandi={r['mandi_id']} "
                  f"h={r['horizon_days']} MAE={_fmt(r['mae'])}")
        if not args.commit:
            print("\ndry run — pass --commit to persist")
            return
        run_tag = args.run_tag or persist.default_run_tag()
        run_id = persist.write_run(conn, run_tag=run_tag, config=config,
                                   git_sha=_git_sha())
        persist.write_predictions(conn, run_id, all_predictions)
        persist.write_metrics(conn, run_id, all_metric_rows)
        print(f"committed run_tag={run_tag} run_id={run_id}")
        print(json.dumps({"run_id": run_id, "run_tag": run_tag}))


if __name__ == "__main__":
    main()
