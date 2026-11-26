"""Daily recommendation job: keeps the quality loop running unattended.

Each day:
  1. Refresh forecasts for the busiest (commodity, mandi) pairs, using the
     backtest-selected model per series (engine.run_daily).
  2. Log today's best-price recommendation for the top commodities, so the
     hit-rate endpoint always has consecutive-day history.

Weekly (Mondays): refresh model_selection with a fresh backtest.

Usage: python scripts/daily_job.py [--pairs 300]
"""
import argparse
import datetime as dt
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.forecasting.engine import run_daily  # noqa: E402
from app.health import alert, check_and_alert  # noqa: E402
from app.recommend import recommend  # noqa: E402
from backtest import run as run_backtest  # noqa: E402

log = logging.getLogger(__name__)


def top_pairs(limit: int) -> list[tuple]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT commodity, mandi, count(*) AS n
               FROM mandi_prices
               WHERE modal_price IS NOT NULL
                 AND arrival_date >= current_date - interval '14 days'
               GROUP BY 1, 2 ORDER BY n DESC LIMIT %s""",
            (limit,),
        )
        return [(r[0], r[1]) for r in cur.fetchall()]


def top_commodities(limit: int) -> list[str]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT commodity, count(DISTINCT mandi) AS n
               FROM mandi_prices
               WHERE arrival_date = (SELECT max(arrival_date) FROM mandi_prices)
               GROUP BY 1 ORDER BY n DESC LIMIT %s""",
            (limit,),
        )
        return [r[0] for r in cur.fetchall()]


def run(n_pairs: int, n_commodities: int) -> dict:
    today = dt.date.today()
    out: dict = {"date": today.isoformat()}

    if today.weekday() == 0:  # Monday: refresh model selection
        out["backtest"] = run_backtest(None, n_pairs, folds=4, recent_days=14)

    pairs = top_pairs(n_pairs)
    with connect() as conn:
        out["forecasts"] = run_daily(conn, pairs=pairs)
        logged = 0
        for c in top_commodities(n_commodities):
            result = recommend(conn, c, limit=5, log_it=True)
            logged += len(result.get("recommendations") or [])
        out["recommendations_logged"] = logged
    # Coverage check after the run; writes a job_alerts row when the feed
    # looks stale/holed so an ingest outage is visible in /admin/health.
    with connect() as conn:
        out["data_health"] = check_and_alert(conn)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pairs", type=int, default=300)
    ap.add_argument("--commodities", type=int, default=10)
    args = ap.parse_args()
    try:
        print(run(args.pairs, args.commodities))
    except Exception as e:
        # Alert before dying so cron silence ≠ success (FPI-003).
        try:
            with connect() as conn:
                alert(conn, "daily_job", f"{type(e).__name__}: {e}")
        except Exception:
            log.exception("could not store the failure alert")
        raise
