#!/usr/bin/env python3
"""Data-health CLI: coverage summary as JSON; exit 1 when unhealthy.

Used by cron/ops and by run_daily.sh after the ingest step. Checks:
  - days behind the latest arrival (feed stopped?)
  - largest gap between arrival dates (the April–November hole class)
  - mandi names differing only by spelling (split series)
Alerts are also written to job_alerts via app.health.check_and_alert.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.health import check_and_alert  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--stale-days", type=int, default=2)
    ap.add_argument("--max-gap-days", type=int, default=3)
    args = ap.parse_args()
    with connect() as conn:
        health = check_and_alert(conn, args.stale_days, args.max_gap_days)
    print(health)
    sys.exit(1 if health["problems"] else 0)
