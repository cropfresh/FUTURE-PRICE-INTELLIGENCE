#!/usr/bin/env python3
"""CLI alert writer for the daily-job shell wrapper.

Usage: python scripts/alert.py "message" [--job daily_job] [--severity error]
Writes a row to job_alerts; on DB failure it prints to stderr and exits 1 so
cron mail picks it up. Non-zero exit keeps `set -e` semantics honest.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.health import alert  # noqa: E402

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("message")
    ap.add_argument("--job", default="daily_job")
    ap.add_argument("--severity", default="error")
    args = ap.parse_args()
    try:
        with connect() as conn:
            alert(conn, args.job, args.message, severity=args.severity)
    except Exception as e:
        print(f"ALERT (unstored, DB unavailable): {args.job}: {args.message} ({e})",
              file=sys.stderr)
        sys.exit(1)
