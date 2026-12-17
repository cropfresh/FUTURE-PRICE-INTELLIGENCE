#!/usr/bin/env python3
"""Multi-horizon benchmark CLI (epic-horizon-engine, story 3.1).

Runs the seven direct per-horizon models against naive and seasonal_naive on
identical calendar-time folds over the continuity-bar evaluated set, printing
per-horizon MAPE for every horizon (7, 14, 30, 60, 90, 120, 180) and the
excluded-series report. Read-only against the canonical store
(market_intel.mandi_prices); memory/planner settings are SET LOCAL (INV-9).

A horizon evaluated on fewer series than the continuity bar requires fails
the run with the horizon named (exit code 2) instead of reporting a
percentage (REQ-20).

Usage (from services/forecast):
  .venv/bin/python scripts/horizon_benchmark.py             # 12 folds
  .venv/bin/python scripts/horizon_benchmark.py --folds 6   # fewer origins
  .venv/bin/python scripts/horizon_benchmark.py --json      # machine report
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import connect
from app.forecasting import benchmark


def print_report(report: dict) -> None:
    folds = report["folds"]
    print(f"folds ({len(folds)}): {folds[0]} .. {folds[-1]} (calendar month "
          "ends, expanding window)")
    print(f"qualified series ({len(report['qualified'])}):")
    for label in report["qualified"]:
        print(f"  {label}")
    print(f"excluded from the continuity bar ({len(report['excluded'])}):")
    for entry in report["excluded"]:
        print(f"  {entry['series']} — {entry['reason']}")
    if report["degenerate_series"]:
        print("excluded from the percentage-error aggregate (below the "
              f"minimum scoring price): {', '.join(report['degenerate_series'])}")
    print()
    header = (f"{'horizon':>7} {'points':>6} "
              + " ".join(f"{m + '_med%':>14} {m + '_mean%':>14}"
                         for m in benchmark.MODEL_NAMES)
              + f" {'direct_mae':>12}")
    print(header)
    for horizon in benchmark.SUPPORTED_HORIZONS:
        stats = report["metrics"].get(str(horizon))
        if not stats:
            continue
        cells = []
        for model in benchmark.MODEL_NAMES:
            s = stats["models"][model]
            med = s["mape_median_pct"]
            mean = s["mape_mean_pct"]
            cells.append(f"{med:14.2f} {mean:14.2f}")
        mae = stats["models"][benchmark.DIRECT]["mae"]
        print(f"{horizon:>7} {stats['n_rows']:>6} " + " ".join(cells)
              + f" {mae:12.2f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folds", type=int, default=benchmark.MAX_FOLDS,
                        help="number of calendar month-end origins")
    parser.add_argument("--json", action="store_true",
                        help="print the full report as JSON")
    args = parser.parse_args()

    # Offline benchmark, not an API connection: the read guard is scoped to
    # API connections and rejects series.py's internal schema probe. Every
    # benchmark query itself reads only market_intel.mandi_prices.
    conn = connect()
    try:
        report = benchmark.run(conn, max_folds=args.folds)
    except benchmark.ContinuityBarError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        print_report(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
