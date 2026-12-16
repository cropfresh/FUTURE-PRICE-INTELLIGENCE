"""Daily recommendation job: keeps the quality loop running unattended.

Each day:
  1. Refresh forecasts for the busiest (commodity, mandi) pairs, using the
     backtest-selected model per series (engine.run_daily).
  2. Log today's best-price recommendation for the top commodities, so the
     hit-rate endpoint always has consecutive-day history.
  3. Record the share of scored forecasts carrying percent error, bias,
     direction and bucket (OKR-2, story 1.1).

Weekly (Mondays): refresh model_selection with a fresh backtest.

Usage: python scripts/daily_job.py [--pairs 300]
"""
import argparse
import datetime as dt
import logging
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import config  # noqa: E402
from app.db import connect  # noqa: E402
from app.forecasting.engine import run_daily  # noqa: E402
from app.health import (alert, check_and_alert, continuity_indicator,
                        record_field_population)  # noqa: E402
from app.recommend import recommend  # noqa: E402
from app.phase2 import reconcile  # noqa: E402
from backtest import run as run_backtest  # noqa: E402

log = logging.getLogger(__name__)


def top_pairs(limit: int) -> list[tuple]:
    from app.forecasting.selection import top_pairs as select_pairs
    with connect() as conn, conn.cursor() as cur:
        return [(c, m) for c, m, _ in
                select_pairs(cur, limit, recent_days=14)]


def top_commodities(limit: int) -> list[str]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT commodity_name, count(DISTINCT market_name) AS n
               FROM market_intel.mandi_prices
               WHERE arrival_date = (SELECT max(arrival_date)
                                     FROM market_intel.mandi_prices)
               GROUP BY 1 ORDER BY n DESC LIMIT %s""",
            (limit,),
        )
        return [r[0] for r in cur.fetchall()]


def log_import_run(conn) -> dict:
    """Write the daily_import_log row the scheduled path never wrote.

    scripts/daily_collect.py (the old manual collector) was the only writer of
    market_intel.daily_import_log, so /admin/health's
    last_successful_ingestion was stuck at 2026-11-25. The scheduled entry
    point (run_daily.sh) runs backfill.py — which does the ingest but may not
    write this log (it is not in this task's file scope) — then this script.
    So the row is recorded here, measured from the tables themselves rather
    than guessed: it reflects what ingest actually left behind. A day whose
    canonical store is missing any configured state is logged as 'partial'
    with those states, so 'ok' still means every state arrived.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
        latest = cur.fetchone()[0]
        if latest is None:
            return {"import_log": "skipped: canonical store empty"}
        cur.execute(
            """SELECT count(*) FROM public.mandi_prices WHERE arrival_date = %s""",
            (latest,),
        )
        fetched = cur.fetchone()[0]
        cur.execute(
            """SELECT count(*) FROM market_intel.mandi_prices
               WHERE arrival_date = %s""",
            (latest,),
        )
        inserted = cur.fetchone()[0]
        cur.execute(
            """SELECT DISTINCT state_name FROM market_intel.mandi_prices
               WHERE arrival_date = %s""",
            (latest,),
        )
        present = {r[0] for r in cur.fetchall()}
        missing = [s for s in config.INGEST_STATES if s not in present]
        status = "partial" if missing else "ok"
        message = f"states missing on {latest}: {missing}" if missing else None
        cur.execute(
            """INSERT INTO market_intel.daily_import_log
                   (finished_at, date_from, date_to, rows_fetched,
                    rows_inserted, status, error_message)
               VALUES (now(), %s, %s, %s, %s, %s, %s)""",
            (latest, latest, fetched, inserted, status, message),
        )
    return {"import_log": {"date": latest.isoformat(), "status": status,
                           "rows_fetched": fetched, "rows_inserted": inserted,
                           "states_missing": missing}}


def run(n_pairs: int, n_commodities: int) -> dict:
    today = dt.date.today()
    out: dict = {"date": today.isoformat()}

    if today.weekday() == 0:  # Monday: refresh model selection
        out["backtest"] = run_backtest(None, n_pairs, folds=4, recent_days=14)

    pairs = top_pairs(n_pairs)
    with connect() as conn:
        out["forecasts"] = run_daily(conn, pairs=pairs)
        try:
            out["evaluation_quality"] = record_field_population(conn)
        except Exception as e:  # noqa: BLE001
            # A missing 026 must not stop tomorrow's forecasts; it must be
            # visible in /admin/health instead.
            alert(conn, "daily_job",
                  f"evaluation quality log not recorded: {e}")
        logged = 0
        for c in top_commodities(n_commodities):
            result = recommend(conn, c, limit=5, log_it=True)
            logged += len(result.get("recommendations") or [])
        out["recommendations_logged"] = logged
        out["import_log"] = log_import_run(conn)
    # Coverage check after the run; writes a job_alerts row when the feed
    # looks stale/holed so an ingest outage is visible in /admin/health.
    with connect() as conn:
        f = out.get("forecasts") or {}
        if f.get("pairs_forecast", 0) == 0:
            # A run that serves nothing is an outage even though no exception
            # was raised: every pair was gated or starved of history.
            alert(conn, "daily_job",
                  f"serving SLO breach: 0 forecasts issued for {today} "
                  f"(skipped {f.get('pairs_skipped')}, gated {f.get('pairs_gated')})",
                  context={"date": today.isoformat(), **f})
        out["data_health"] = check_and_alert(conn)
        # REQ-09: refresh the top-200 SLI once a day, then report it. The
        # refresh scans the store, so the health read polls only the matview;
        # a failed refresh or report is a job_alerts row, not a crashed run.
        try:
            with conn.cursor() as cur:
                cur.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY "
                            "market_intel.continuity_sli_top200")
        except Exception as e:  # noqa: BLE001
            alert(conn, "daily_job",
                  f"continuity SLI not refreshed: {e}")
        try:
            out["continuity"] = continuity_indicator(conn)
        except Exception as e:  # noqa: BLE001
            out["continuity"] = {"ok": False, "error": str(e)}
            alert(conn, "daily_job",
                  f"continuity indicator not reported: {e}")
        # REQ-08: reconcile the derived stores to the canonical row count once
        # a day; a dishonest store is recorded in reconciliation_log and raises
        # a job_alerts row, never a crashed run. The missing-days measurement
        # scans the canonical store, so this lives in the daily job — the
        # health read polls only the log table.
        try:
            out["reconciliation"] = reconcile.check_and_alert(conn)
        except Exception as e:  # noqa: BLE001
            alert(conn, "daily_job", f"reconciliation not recorded: {e}")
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
