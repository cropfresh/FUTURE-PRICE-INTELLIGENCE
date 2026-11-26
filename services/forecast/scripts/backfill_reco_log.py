"""Backfill recommendation_log for past days so the hit-rate endpoint has
consecutive-day history to score.

For each of the last N days and each commodity with data that day, re-runs
the recommendation engine against the data as it stood on that day (snapshot
mode: recommend(..., as_of=d, log_it=True)) and stores the top-ranked mandis.

Usage: .venv/bin/python (from services/forecast) scripts/backfill_reco_log.py [--days 30]
       [--commodities 8]
"""
import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.recommend import recommend  # noqa: E402


def run(days: int, n_commodities: int) -> dict:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT commodity, count(DISTINCT arrival_date) AS n
               FROM mandi_prices
               WHERE arrival_date >= CURRENT_DATE - %s AND modal_price IS NOT NULL
               GROUP BY 1 ORDER BY n DESC LIMIT %s""",
            (days, n_commodities),
        )
        commodities = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT max(arrival_date) FROM mandi_prices")
        latest = cur.fetchone()[0]

        logged = snapshots = 0
        for d in range(days - 1, -1, -1):  # ascending so ranks are as-of-day
            as_of = latest - dt.timedelta(days=d)
            for c in commodities:
                # Re-rank only on data up to as_of; recommend() handles filters.
                cur.execute(
                    "SELECT 1 FROM mandi_prices WHERE commodity = %s AND arrival_date = %s",
                    (c, as_of),
                )
                if not cur.fetchone():
                    continue
                result = recommend(conn, c, limit=5, log_it=True, as_of=as_of)
                if result.get("recommendations"):
                    snapshots += 1
                    logged += len(result["recommendations"])
        return {"commodities": commodities, "days": days, "snapshots": snapshots,
                "log_rows": logged}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--commodities", type=int, default=8)
    args = ap.parse_args()
    print(run(args.days, args.commodities))
