"""Promote landed-but-never-promoted days from public.mandi_prices.

Why: bulk loads (2026-11-25, 12-05, 12-10..12-14) landed rows in the landing
table, but the daily job promotes only the latest arrival_date, so ~1.6M valid
rows never reached market_intel.mandi_prices. This driver replays the SAME two
statements the ingest path uses (_ARCHIVE_EXISTING + CanonicalUpsert from
app.ingestion.datagov) per arrival_date -- no data.gov.in calls, no new SQL.

Honest provenance: rows are stamped source_file='landing-backfill:<day>' so a
duplicate landing of the same feed later is still logged as a duplicate, not
silently upserted.

Safety: DRY RUN by default (counts only, writes nothing). --apply performs the
bulk write and needs explicit user approval; every day commits separately, and
a re-run simply finds nothing left to do (both statements are anti-join
idempotent).

Usage (repo root):
    set -a && . ./.env && set +a
    services/forecast/.venv/bin/python services/forecast/scripts/promote_landed_backlog.py            # dry run
    services/forecast/.venv/bin/python services/forecast/scripts/promote_landed_backlog.py --apply    # bulk write
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import psycopg  # noqa: E402

from app.ingestion.datagov import _ARCHIVE_EXISTING, CanonicalUpsert  # noqa: E402

# Days whose valid, resolvable rows are absent from the canonical store.
# Two stages: a raw-key match proves the resolved identity is present too, so
# the costly resolved probes run only on the raw-key misses (same shape as
# tests/test_phase1_schema_and_merge.py::test_no_unmigrated_valid_public_rows).
BACKLOG_DAYS = """
WITH raw_missing AS (
  SELECT p.state, p.district, p.mandi, p.commodity, p.variety, p.grade,
         p.arrival_date
  FROM public.mandi_prices p
  WHERE p.modal_price > 0 AND p.arrival_date IS NOT NULL
    AND p.commodity IS NOT NULL AND p.mandi IS NOT NULL
    AND NOT EXISTS (
      SELECT 1 FROM market_intel.mandi_prices m
      WHERE m.state_name = p.state
        AND m.district_name IS NOT DISTINCT FROM p.district
        AND m.market_name = p.mandi
        AND m.commodity_name = p.commodity
        AND m.variety IS NOT DISTINCT FROM p.variety
        AND m.grade IS NOT DISTINCT FROM p.grade
        AND m.arrival_date = p.arrival_date)
), resolved AS (
  SELECT p.*, s0.canon_state, s0.state_norm,
         public.fpi_canonical_location('district', s0.canon_state,
             p.district) AS canon_district,
         public.fpi_canonical_location('market', s0.canon_state,
             p.mandi) AS canon_market,
         public.fpi_canonical_commodity(p.commodity) AS canon_commodity
  FROM raw_missing p, LATERAL (
    SELECT public.fpi_canonical_state(p.state) AS canon_state,
           public.fpi_norm(public.fpi_canonical_state(p.state)) AS state_norm
  ) s0
)
SELECT p.arrival_date, count(*) AS missing
FROM resolved p
WHERE (EXISTS (
    SELECT 1 FROM market_intel.market_alias a
    WHERE a.state_name = p.canon_state AND a.raw_name = p.mandi)
  OR EXISTS (
    SELECT 1 FROM public.location_alias la
    WHERE la.kind = 'market'
      AND la.state_norm = p.state_norm
      AND la.norm_key = public.fpi_norm(p.mandi)))
  AND NOT EXISTS (
    SELECT 1 FROM market_intel.mandi_prices m
    WHERE m.state_name = p.canon_state
      AND m.district_name IS NOT DISTINCT FROM p.canon_district
      AND m.market_name = p.canon_market
      AND m.commodity_name = p.canon_commodity
      AND m.variety IS NOT DISTINCT FROM p.variety
      AND m.grade IS NOT DISTINCT FROM p.grade
      AND m.arrival_date = p.arrival_date)
GROUP BY p.arrival_date
ORDER BY p.arrival_date
"""


def promote_day(cur, day) -> int:
    cur.execute(_ARCHIVE_EXISTING, {"arrival_date": day, "source_file": f"landing-backfill:{day}"})
    cur.execute(CanonicalUpsert, {"arrival_date": day, "source_file": f"landing-backfill:{day}"})
    return cur.rowcount


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="perform the bulk promotion write (default: dry run)")
    args = ap.parse_args()

    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        print(json.dumps({"error": "DATABASE_URL not set"}))
        return 2

    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(BACKLOG_DAYS)
        days = [(d, n) for d, n in cur.fetchall()]
        total = sum(n for _, n in days)
        print(json.dumps({"phase": "plan", "apply": args.apply,
                          "days": len(days), "rows": total}, default=str), flush=True)
        if not args.apply:
            for d, n in days:
                print(json.dumps({"day": str(d), "missing": n}, default=str), flush=True)
            print(json.dumps({"phase": "dry-run", "rows": total,
                              "note": "no writes; pass --apply to promote"}), flush=True)
            return 0

        promoted = 0
        for i, (day, expected) in enumerate(days, 1):
            t0 = time.time()
            n = promote_day(cur, day)
            conn.commit()
            promoted += n
            print(json.dumps({"phase": "apply", "day": str(day), "promoted": n,
                              "expected": expected, "cumulative": promoted,
                              "seconds": round(time.time() - t0, 1),
                              "done": i, "days": len(days)}, default=str), flush=True)
        print(json.dumps({"phase": "done", "promoted": promoted,
                          "days": len(days)}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
