#!/usr/bin/env python3
"""Gated rebuild of public.daily_mandi_price_aggregates from the canonical store.

Story 1.5: the aggregate store was built from the legacy price table, so it
holds 8.4M observations against 31.8M canonical rows. This driver rebuilds it
from market_intel.mandi_prices ONLY (AGENTS.md §0): masters -> pair DQ ->
coverage pre-check -> daily aggregates -> count post-check, all in ONE
transaction. Any failure (or the final count mismatch) rolls back, leaving
the previous aggregate store intact — TRUNCATE is transactional.

DRY RUN by default: reads counts and prints a JSON report, writes nothing.
--apply performs the rebuild and needs explicit user approval.

The work_mem bump is SET LOCAL (transaction-scoped), never ALTER DATABASE or
session-level SET, so it cannot leak past the rebuild.

Usage (from services/forecast):
  .venv/bin/python scripts/rebuild_aggregates.py            # dry run
  .venv/bin/python scripts/rebuild_aggregates.py --apply    # rebuild (gated)
"""
import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from psycopg import sql  # noqa: E402

from app.db import connect  # noqa: E402
from app.phase1 import build_aggregates, build_masters, dq  # noqa: E402

# PostgreSQL memory units; plain numbers mean kB.
_WORK_MEM_RE = re.compile(r"^(\d+(kB|MB|GB|TB)?)$")
_ARCHIVE_MIN_DATE = dt.date(2020, 1, 1)

# Distinct canonical (commodity, state, market) spellings the current masters
# cannot resolve. Zero after build_masters.run() from the same canonical store.
_COVERAGE_SQL = """
WITH triples AS MATERIALIZED (
  SELECT DISTINCT mp.commodity_name, mp.state_name, mp.market_name
    FROM market_intel.mandi_prices mp
)
SELECT
  (SELECT count(DISTINCT t.commodity_name)
     FROM triples t
    WHERE t.commodity_name IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM commodity_alias ca
                       WHERE ca.raw_name = t.commodity_name)),
  (SELECT count(DISTINCT t.state_name)
     FROM triples t
    WHERE t.state_name IS NOT NULL
      AND NOT EXISTS (SELECT 1 FROM state_master sm
                       WHERE sm.state_norm = public.fpi_norm(t.state_name))),
  (SELECT count(DISTINCT (t.state_name, t.market_name))
     FROM triples t
    WHERE t.state_name IS NOT NULL AND t.market_name IS NOT NULL
      AND NOT EXISTS (
        SELECT 1 FROM mandi_master mm
          JOIN state_master sm ON sm.state_id = mm.state_id
         WHERE sm.state_norm = public.fpi_norm(t.state_name)
           AND mm.mandi_norm = public.fpi_norm(t.market_name)))
"""


def preflight(conn):
    """Refuse anything but the permanent canonical archive (§0)."""
    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), "
                    "to_regclass('market_intel.mandi_prices') IS NOT NULL")
        database, has_source = cur.fetchone()
    if database != "market_intel":
        raise RuntimeError(f"refusing database {database!r}: expected market_intel")
    if not has_source:
        raise RuntimeError("market_intel.mandi_prices not found")
    with conn.cursor() as cur:
        cur.execute("SELECT min(arrival_date), max(arrival_date), count(*) "
                    "FROM market_intel.mandi_prices")
        first, last, rows = cur.fetchone()
    if first != _ARCHIVE_MIN_DATE:
        raise RuntimeError(
            f"archive starts {first}, expected {_ARCHIVE_MIN_DATE} — "
            "not the full CropFresh archive")
    if not rows:
        raise RuntimeError("market_intel.mandi_prices is empty")
    return {"database": database, "first_date": first, "last_date": last,
            "canonical_count": rows}


def coverage_gaps(conn):
    """Unresolved distinct commodity/state/market spellings in the canonical store."""
    with conn.cursor() as cur:
        cur.execute(_COVERAGE_SQL)
        commodities, states, markets = cur.fetchone()
    return {"commodities": commodities, "states": states, "markets": markets}


def _canonical_count(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM market_intel.mandi_prices")
        return cur.fetchone()[0]


def _store_counts(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), COALESCE(sum(observation_count), 0) "
                    "FROM public.daily_mandi_price_aggregates")
        rows, obs = cur.fetchone()
    return int(rows), int(obs)


def measure(conn):
    """Read-only report: canonical rows vs aggregate store rows/observations."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), min(arrival_date), max(arrival_date) "
                    "FROM market_intel.mandi_prices")
        canonical_count, first, last = cur.fetchone()
        cur.execute("SELECT count(*), COALESCE(sum(observation_count), 0), "
                    "min(price_date), max(price_date) "
                    "FROM public.daily_mandi_price_aggregates")
        store_rows, store_obs, store_first, store_last = cur.fetchone()
    return {
        "source": "market_intel.mandi_prices",
        "canonical_count": int(canonical_count),
        "canonical_first_date": str(first),
        "canonical_last_date": str(last),
        "store_rows": int(store_rows),
        "store_observation_sum": int(store_obs),
        "store_first_date": str(store_first) if store_first else None,
        "store_last_date": str(store_last) if store_last else None,
        "difference": int(store_obs) - int(canonical_count),
        "coverage_gaps": coverage_gaps(conn),
    }


def _analyze(conn):
    with conn.cursor() as cur:
        cur.execute("ANALYZE public.daily_mandi_price_aggregates")


def apply(conn, work_mem="1GB"):
    """Rebuild masters, pair DQ and the aggregate store in one transaction."""
    if not _WORK_MEM_RE.match(work_mem):
        raise ValueError(f"invalid work_mem: {work_mem!r}")
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(sql.SQL("SET LOCAL work_mem = {}").format(
                sql.Literal(work_mem)))
            cur.execute("SET LOCAL statement_timeout = 0")
        build_masters.run(conn)
        dq.run(conn)
        gaps = coverage_gaps(conn)
        if any(gaps.values()):
            raise RuntimeError(f"coverage gaps after masters rebuild: {gaps}; "
                               "refusing to truncate the aggregate store")
        build_aggregates.run(conn)
        store_rows, store_obs = _store_counts(conn)
        canonical_count = _canonical_count(conn)
        if store_obs != canonical_count:
            raise RuntimeError(
                f"aggregate store observations {store_obs} != canonical rows "
                f"{canonical_count}; rolled back")
        result = {
            "canonical_count": canonical_count,
            "store_rows": store_rows,
            "store_observation_sum": store_obs,
            "difference": store_obs - canonical_count,
        }
    _analyze(conn)
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--apply", action="store_true",
                    help="perform the rebuild write (default: dry run)")
    ap.add_argument("--work-mem", default="1GB",
                    help="transaction-local work_mem (default: 1GB)")
    args = ap.parse_args(argv)
    if not _WORK_MEM_RE.match(args.work_mem):
        ap.error(f"invalid --work-mem: {args.work_mem!r}")
    try:
        with connect(canonical_only=True) as conn:
            pf = preflight(conn)
            if args.apply:
                out = apply(conn, work_mem=args.work_mem)
                print(json.dumps({"dry_run": False, "source": "market_intel.mandi_prices",
                                  "database": pf["database"], "work_mem": args.work_mem,
                                  **out}, default=str), flush=True)
            else:
                report = measure(conn)
                print(json.dumps({"dry_run": True, "database": pf["database"],
                                  "note": "no writes; pass --apply to rebuild",
                                  **report}, default=str), flush=True)
        return 0
    except Exception as exc:  # report as JSON, non-zero exit
        print(json.dumps({"error": str(exc)}), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
