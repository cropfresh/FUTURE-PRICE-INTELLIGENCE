"""Backfill forecast_evaluations for past target dates that have actuals.

The daily job scores yesterday's targets. After a missed run, a restore, or a
feed gap, older forecasts would never be scored; this walks every due date with
an actual price and no evaluation yet. Idempotent: the unique index from
db/init/012_forecast_accuracy.sql makes a repeat insert a no-op.

Usage: python scripts/backfill_evaluations.py [--days 90]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.forecasting.engine import evaluate_yesterday  # noqa: E402


def main(days: int) -> int:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT pf.forecast_for_date
               FROM price_forecasts pf
               JOIN mandi_prices mp
                 ON mp.commodity = pf.commodity AND mp.mandi = pf.mandi
                AND mp.arrival_date = pf.forecast_for_date
                AND mp.modal_price > 0
               WHERE pf.forecast_for_date < current_date
                 AND pf.forecast_for_date >= current_date - %s
                 AND NOT EXISTS (
                     SELECT 1 FROM forecast_evaluations fe
                     WHERE fe.commodity = pf.commodity
                       AND fe.mandi = pf.mandi
                       AND fe.forecast_for_date = pf.forecast_for_date
                       AND fe.model = pf.model
                       AND fe.horizon_days = pf.horizon_days)
               ORDER BY 1""",
            (days,),
        )
        dates = [r[0] for r in cur.fetchall()]

    total = 0
    for day in dates:
        with connect() as conn:
            total += evaluate_yesterday(conn, for_date=day)
    print(f"backfilled {total} evaluations across {len(dates)} dates")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=90)
    args = ap.parse_args()
    sys.exit(main(args.days))
