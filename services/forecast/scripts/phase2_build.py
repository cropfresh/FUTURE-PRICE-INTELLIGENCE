#!/usr/bin/env python3
"""Phase 2 build CLI: canonical name hygiene and the calendar gap ledger.

Usage (from services/forecast):
  .venv/bin/python scripts/phase2_build.py --all
  .venv/bin/python scripts/phase2_build.py --links --quarantine
  .venv/bin/python scripts/phase2_build.py --arrivals --gaps
  .venv/bin/python scripts/phase2_build.py --quality
  .venv/bin/python scripts/phase2_build.py --report          # read-only

Every step is derived from market_intel.mandi_prices and safe to re-run; each
run is recorded in market_intel.hygiene_runs with its counts.
"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import connect  # noqa: E402
from app.phase2 import canonical, gaps, hygiene, quality  # noqa: E402


def record_run(conn, run_id, step, stats, status="ok"):
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_intel.hygiene_runs
                   (run_id, step, started_at, finished_at, status, stats)
               VALUES (%s, %s, now(), now(), %s, %s)
               ON CONFLICT (run_id) DO UPDATE
                  SET finished_at = now(),
                      status = EXCLUDED.status,
                      stats = market_intel.hygiene_runs.stats || EXCLUDED.stats""",
            (run_id, step, status, json.dumps(stats, default=str)),
        )


def report(conn):
    print("-- mandi_geo links (state/district/market triples) --")
    for matched, method, triples, rows in canonical.summary(conn):
        print(f"   matched={matched!s:5} {method:20} triples={triples:6} rows={rows:,}")
    print("\n-- largest unmatched triples --")
    for row in canonical.unmatched(conn, 10):
        print(f"   {row[4]:>8,} rows  {row[0]} / {row[1]} / {row[2]}  ({row[3]})")

    print("\n-- quarantine ledger --")
    with conn.cursor() as cur:
        cur.execute(
            """SELECT reason, count(*), count(DISTINCT (commodity_name, state_name, market_name))
                 FROM market_intel.price_quarantine GROUP BY 1 ORDER BY 2 DESC"""
        )
        for reason, rows, series in cur.fetchall():
            print(f"   {reason:20} rows={rows:>9,} series={series}")

    print("\n-- arrival availability --")
    series, with_arr, observed, arrivals = hygiene.coverage_summary(conn)
    print(f"   series={series} with_arrivals={with_arr} "
          f"observed_series_days={observed:,} arrival_series_days={arrivals:,}")

    print("\n-- commodity x mandi data quality --")
    q_series, q_rows, q_missing, q_outliers, q_latest = quality.summary(conn)
    print(f"   series={q_series:,} rows={q_rows:,} missing_arrivals={q_missing:,} "
          f"with_outliers={q_outliers:,} latest={q_latest}")

    print("\n-- calendar gaps --")
    for gap_class, count, days, series in gaps.summary(conn):
        print(f"   {gap_class:13} gaps={count:>8,} days={days:>10,} series={series}")
    print("\n-- longest gaps --")
    for row in gaps.longest(conn, 8):
        print(f"   {row[6]:>5}d {row[0]:13} {row[1]} / {row[2]} / {row[3]} "
              f"{row[4]} -> {row[5]} ({row[7]})")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--links", action="store_true", help="rebuild public.mandi_geo_link")
    ap.add_argument("--quarantine", action="store_true", help="rebuild the price quarantine ledger")
    ap.add_argument("--arrivals", action="store_true", help="rebuild arrival availability flags")
    ap.add_argument("--gaps", action="store_true", help="rebuild the calendar gap ledger")
    ap.add_argument("--quality", action="store_true",
                    help="rebuild market_intel.commodity_mandi_data_quality")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--all", action="store_true", help="everything above")
    args = ap.parse_args()
    steps = ("links", "quarantine", "arrivals", "gaps", "quality", "report")
    if args.all:
        args.links = args.quarantine = args.arrivals = args.gaps = True
        args.quality = args.report = True
    if not any(getattr(args, step) for step in steps):
        ap.error("nothing to do: pass --all or a step flag")

    run_id = "phase2-" + dt.datetime.now().strftime("%Y%m%dT%H%M%S")
    with connect() as conn:
        # app.db.connect() is autocommit: the rebuild steps use ON COMMIT DROP
        # staging tables and a named cursor, so they run in one transaction.
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SET statement_timeout = '3600s'")

        if args.links:
            counts = canonical.refresh(conn)
            record_run(conn, run_id, "links", dict(counts))
            print(f"links: {sum(counts.values())} triples refreshed "
                  f"({counts.get('normalized', 0)} normalized, "
                  f"{counts.get('unmatched_geo_state', 0) + counts.get('unmatched_geo_mandi', 0) + counts.get('unmatched_geo_district', 0)} unmatched)")
        if args.quarantine:
            counts = hygiene.refresh_quarantine(conn, run_id)
            record_run(conn, run_id, "quarantine", dict(counts))
            print(f"quarantine: {sum(counts.values())} rows flagged {dict(counts)}")
        if args.arrivals:
            n = hygiene.refresh_arrivals(conn, run_id)
            record_run(conn, run_id, "arrivals", {"series": n})
            print(f"arrivals: {n} series flagged in arrival_availability")
        if args.quality:
            n = quality.refresh(conn, run_id)
            record_run(conn, run_id, "quality", {"series": n})
            print(f"quality: {n} commodity x mandi series in commodity_mandi_data_quality")
        if args.gaps:
            stats = gaps.refresh(conn, run_id)
            record_run(conn, run_id, "gaps", dict(stats))
            print(f"gaps: {stats['gaps']} gap runs over {stats['gap_days']} series-days "
                  f"({stats['upstream_gap']} upstream, {stats['ingest_gap']} ingest)")
        if args.report:
            report(conn)
    return 0


if __name__ == "__main__":
    sys.exit(main())
