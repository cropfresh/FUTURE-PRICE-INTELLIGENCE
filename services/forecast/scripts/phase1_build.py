#!/usr/bin/env python3
"""Phase 1 data-foundation build CLI.

Usage (from services/forecast):
  .venv/bin/python scripts/phase1_build.py --all
  .venv/bin/python scripts/phase1_build.py --masters --dq --aggregates --report
  .venv/bin/python scripts/phase1_build.py --report          # read-only
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import connect  # noqa: E402
from app.phase1 import build_aggregates, build_masters, dq, reports  # noqa: E402

REPORT_COMMODITIES = ["Ragi (Finger Millet)", "Tomato", "Onion", "Beans"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--masters", action="store_true")
    ap.add_argument("--dq", action="store_true")
    ap.add_argument("--aggregates", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--all", action="store_true", help="everything above")
    ap.add_argument("--commodity", help="restrict the build to one raw commodity name")
    args = ap.parse_args()
    if args.all:
        args.masters = args.dq = args.aggregates = args.report = True
    if not (args.masters or args.dq or args.aggregates or args.report):
        ap.error("nothing to do: pass --all or a step flag")

    with connect() as conn:
        if args.masters:
            build_masters.run(conn, args.commodity)
            print("masters: built state/district/commodity/mandi masters")
        if args.dq:
            dq.refresh_outlier_flags(conn, args.commodity)
            dq.run(conn, args.commodity)
            print("dq: rebuilt commodity_mandi_data_quality")
        if args.aggregates:
            n = build_aggregates.run(conn, args.commodity)
            print(f"aggregates: {n} daily rows in daily_mandi_price_aggregates")
        if args.report:
            rows = reports.coverage_by_state(conn, REPORT_COMMODITIES)
            print(reports.format_table(rows))
            variants, unmatched = reports.name_consistency(conn)
            print(f"\ncommodities with multiple raw spellings: {len(variants)}")
            for name, n in variants[:10]:
                print(f"  {name}: {n} spellings")
            print(f"mandis without geo coordinates: {unmatched}")


if __name__ == "__main__":
    main()
