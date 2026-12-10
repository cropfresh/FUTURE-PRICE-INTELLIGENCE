"""Live forecast accuracy report: MAPE and MAE per commodity.

Reads `backtests.v_forecast_vs_actual` (db/init/012_forecast_accuracy.sql),
which joins each stored forecast to the reported mandi price for its target
date. Evaluations appear the day after a forecast target, so a freshly
restored database prints "no evaluated forecasts" until the daily job has run
on consecutive days.

Usage:
    python scripts/accuracy_report.py [--days 30] [--commodity Tomato]

The daily job appends this report to logs/fpi_daily.log (run_daily.sh).
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402


def report(days: int, commodity: str | None = None) -> int:
    where = "forecast_for_date >= current_date - %s"
    params: list = [days]
    if commodity:
        where += " AND commodity = %s"
        params.append(commodity)
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT commodity,
                       count(*) AS n,
                       round(avg(abs_error)::numeric, 2) AS mae,
                       round((avg(abs_error / NULLIF(actual_price, 0))
                              * 100)::numeric, 2) AS mape_pct,
                       min(forecast_for_date) AS first_date,
                       max(forecast_for_date) AS last_date
                FROM backtests.v_forecast_vs_actual
                WHERE {where}
                GROUP BY commodity
                ORDER BY mape_pct NULLS LAST, commodity""",
            params,
        )
        rows = cur.fetchall()

    if not rows:
        print(f"accuracy: no evaluated forecasts in the last {days} days "
              "(evaluations appear the day after a forecast target)")
        return 0

    print(f"accuracy: MAPE/MAE per commodity, last {days} days")
    print(f"{'commodity':32} {'n':>6} {'MAE':>10} {'MAPE %':>8}  window")
    for name, n, mae, mape, first, last in rows:
        print(f"{name[:32]:32} {n:>6} {mae:>10} {mape:>8}  {first}..{last}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--commodity")
    args = ap.parse_args()
    sys.exit(report(args.days, args.commodity))
