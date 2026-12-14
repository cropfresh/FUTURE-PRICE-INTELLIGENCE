#!/usr/bin/env python3
"""Repair and recompute the error columns on public.forecast_evaluations.

    python scripts/backfill_evaluation_columns.py [--dry-run] [--all]

Default mode fills rows that were written before the live writer computed the
error columns (`actual_arrival_date IS NULL`). `--all` recomputes every row,
which is what the 2026-12 repair run needed: 131 rows had direction_correct
NULL because the *calendar* origin day had no reported price (the origin day
falls inside the 2026-04-22..11-25 upstream hole), not because the direction
was unknowable.

Direction now means: did the pair move, from the last price actually observed
on or before the origin date, in the direction the forecast said? The baseline
that answered it is stored (origin_date, origin_price, gap_age_days) so a
reader can audit the call. When no observation exists inside the lookback the
row is left unjudged — a hole is not a directional miss.

`signed_pct_error` is (forecast - actual) / actual: negative = under-forecast.
`pct_error` is its absolute value; `horizon_bucket` is a generated column.

Exit code 0. Safe to re-run: every update is a full row rewrite from the
canonical series, so a second run writes identical values.
"""
import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.forecasting.engine import model_family  # noqa: E402
from app.forecasting.series import load_series_until  # noqa: E402

LOOKBACK_DAYS = 60


def main(dry_run: bool, every_row: bool) -> int:
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SET statement_timeout = '900s';"
                    " SET work_mem = '1GB'; SET enable_nestloop = off;")
        where = "" if every_row else "WHERE actual_arrival_date IS NULL"
        cur.execute(
            f"""SELECT commodity, mandi, forecast_for_date, model, horizon_days,
                       forecast_price, actual_price
                FROM forecast_evaluations
                {where}
                ORDER BY forecast_for_date, commodity, mandi, horizon_days""")
        rows = cur.fetchall()
        if not rows:
            print("nothing to backfill: every evaluation row already carries"
                  " its error columns (use --all to recompute them anyway)")
            return 0

        # Series are loaded once per pair, not once per row: the repair touches
        # hundreds of rows over a handful of pairs.
        pairs = sorted({(r[0], r[1]) for r in rows})
        series = {p: load_series_until(cur, p[0], p[1], dt.date(2100, 1, 1))
                  for p in pairs}

        updated = judged = unjudged = stale = 0
        for (commodity, mandi, for_date, model, horizon,
             f, a) in rows:
            f, a = float(f), float(a)
            signed = (f - a) / a if a else None
            horizon = int(horizon or 0)
            origin_date = for_date - dt.timedelta(days=horizon)
            dates = series[(commodity, mandi)][0]
            prices = series[(commodity, mandi)][1]
            before = [i for i, d in enumerate(dates) if d <= origin_date]
            direction = None
            origin_price = None
            gap_age = None
            if before:
                obs_date, origin_price = dates[before[-1]], prices[before[-1]]
                gap_age = (origin_date - obs_date).days
            if gap_age is not None and gap_age <= LOOKBACK_DAYS:
                direction = bool((f >= origin_price) == (a >= origin_price))
                judged += 1
                if gap_age > 7:
                    stale += 1
            else:
                unjudged += 1
            if dry_run:
                updated += 1
                continue
            cur.execute(
                """UPDATE forecast_evaluations
                   SET signed_pct_error = %s, pct_error = %s,
                       direction_correct = %s, actual_arrival_date = %s,
                       origin_date = %s, origin_price = %s, gap_age_days = %s,
                       model_family = %s
                   WHERE commodity = %s AND mandi = %s
                     AND forecast_for_date = %s AND model = %s
                     AND horizon_days IS NOT DISTINCT FROM %s""",
                (signed, abs(signed) if signed is not None else None,
                 direction, for_date, origin_date, origin_price, gap_age,
                 model_family(model),
                 commodity, mandi, for_date, model, horizon or None),
            )
            updated += cur.rowcount
        if not dry_run:
            conn.commit()
        print(f"{'would update' if dry_run else 'updated'} {updated} rows:"
              f" {judged} judged against a real origin observation"
              f" ({stale} from a baseline older than 7 days),"
              f" {unjudged} left unjudged (no observation within"
              f" {LOOKBACK_DAYS}d of origin)")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", dest="every_row", action="store_true",
                    help="recompute every row, not only the never-filled ones")
    args = ap.parse_args()
    sys.exit(main(args.dry_run, args.every_row))
