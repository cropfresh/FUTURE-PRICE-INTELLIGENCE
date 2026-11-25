"""Retention job (FPI-002 phase B2): archive expired forecast rows.

Stale data is flagged, never hidden (project rule 2), but rows older than
--keep-days have no advisory value and only bloat the hypertable. This job
MOVES them to price_forecasts_archive (soft-delete) in one transaction:
nothing is destroyed, the API just stops serving them.

Run daily after daily_job.py (cron, see run_daily.sh):
    DATABASE_URL=... python scripts/retention.py            # default 60 days
    python scripts/retention.py --keep-days 90 --dry-run
"""
import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import DATABASE_URL  # noqa: E402
from app.db import connect  # noqa: E402

DEFAULT_KEEP_DAYS = 60


def run(conn, keep_days: int = DEFAULT_KEEP_DAYS, dry_run: bool = False) -> dict:
    cutoff = dt.date.today() - dt.timedelta(days=keep_days)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM price_forecasts WHERE forecast_for_date < %s",
            (cutoff,),
        )
        n = cur.fetchone()[0]
        if dry_run or n == 0:
            return {"cutoff": cutoff.isoformat(), "archived": 0, "dry_run": dry_run}
        cur.execute(
            """INSERT INTO price_forecasts_archive
                   (commodity, mandi, forecast_for_date, horizon_days,
                    forecast_price, ci_low, ci_high, model, model_version,
                    historical_accuracy, generated_at, stale)
               SELECT commodity, mandi, forecast_for_date, horizon_days,
                      forecast_price, ci_low, ci_high, model, model_version,
                      historical_accuracy, generated_at, stale
               FROM price_forecasts WHERE forecast_for_date < %s""",
            (cutoff,),
        )
        cur.execute("DELETE FROM price_forecasts WHERE forecast_for_date < %s", (cutoff,))
    conn.commit()
    return {"cutoff": cutoff.isoformat(), "archived": int(n), "dry_run": False}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep-days", type=int, default=DEFAULT_KEEP_DAYS)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    conn = connect()
    try:
        print(run(conn, keep_days=args.keep_days, dry_run=args.dry_run))
    finally:
        conn.close()
