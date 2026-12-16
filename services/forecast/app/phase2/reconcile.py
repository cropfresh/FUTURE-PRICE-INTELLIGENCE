"""Store reconciliation against the canonical price store (REQ-08, story 1.4).

`report()` measures, in one pass, whether each derived store still explains
the canonical row count:

- the data-quality mart: ``sum(row_count)`` must equal the canonical rows;
- the aggregate store: ``sum(observation_count)`` must equal the canonical
  rows;
- the gap ledger: its ``sum(gap_days)`` must equal the canonical missing
  days (first→last span minus the days actually present per series).

`record()` persists a report row to ``market_intel.reconciliation_log`` so
``/admin/health`` can surface it without scanning the 31.8M-row canonical
store per request. Store names are overridable so a test can point one at a
scratch table and prove a dishonest store is named, never hidden.
"""
from __future__ import annotations

import json
import re

from psycopg import sql

from app.health import alert

# Guards identifier interpolation of the overridable store names.
_IDENT = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(\.[a-zA-Z_][a-zA-Z0-9_]*)?$")

_MISSING_DAYS = """
SELECT COALESCE(sum(span_days - present_days), 0)
  FROM (
    SELECT max(arrival_date) - min(arrival_date) + 1 AS span_days,
           count(DISTINCT arrival_date) AS present_days
      FROM market_intel.mandi_prices
     GROUP BY state_name, district_name, market_name, commodity_name
  ) s
"""


def _store(name: str) -> sql.SQL:
    if not _IDENT.match(name):
        raise ValueError(f"invalid store name: {name!r}")
    return sql.SQL(name)


def report(conn, *, data_quality_store: str = "market_intel.commodity_mandi_data_quality",
           aggregate_store: str = "public.daily_mandi_price_aggregates",
           ledger_store: str = "market_intel.calendar_gaps",
           ledger_missing_days: int | None = None) -> dict:
    """Measure every store against the canonical row count.

    `ledger_missing_days` lets a test inject the canonical missing-days figure
    instead of paying the full-series span scan; the daily job always computes
    it (the default None).
    """
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM market_intel.mandi_prices")
        (canonical_rows,) = cur.fetchone()

        cur.execute(sql.SQL("SELECT count(*), COALESCE(sum(row_count), 0) FROM {}")
                    .format(_store(data_quality_store)))
        _, dq_sum = cur.fetchone()

        cur.execute(sql.SQL("SELECT count(*), COALESCE(sum(observation_count), 0) FROM {}")
                    .format(_store(aggregate_store)))
        _, agg_sum = cur.fetchone()

        cur.execute(sql.SQL("SELECT COALESCE(sum(gap_days), 0) FROM {}")
                    .format(_store(ledger_store)))
        (ledger_days,) = cur.fetchone()

        if ledger_missing_days is None:
            cur.execute(_MISSING_DAYS)
            (missing_days,) = cur.fetchone()
        else:
            missing_days = ledger_missing_days

    def _store_row(label: str, rows: int, canonical: int, measured_from: str) -> dict:
        return {"store": label, "rows": int(rows), "canonical_rows": int(canonical),
                "difference": int(rows) - int(canonical),
                "reconciled": int(rows) == int(canonical),
                "measured_from": measured_from}

    stores = [
        _store_row(data_quality_store, dq_sum, canonical_rows,
                   "sum(row_count) vs canonical count(*)"),
        _store_row(aggregate_store, agg_sum, canonical_rows,
                   "sum(observation_count) vs canonical count(*)"),
        _store_row(ledger_store, ledger_days, missing_days,
                   "sum(gap_days) vs canonical missing days"),
    ]
    return {"canonical_rows": int(canonical_rows), "stores": stores,
            "all_reconciled": all(s["reconciled"] for s in stores)}


def record(conn, rep: dict) -> int:
    """Persist a report row; returns the log row id."""
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_intel.reconciliation_log
                   (all_reconciled, report)
               VALUES (%s, %s) RETURNING id""",
            (rep["all_reconciled"], json.dumps(rep)),
        )
        return cur.fetchone()[0]


def latest(conn) -> dict | None:
    """The most recent report row for /admin/health (None before the first run)."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT created_at, all_reconciled, report
                 FROM market_intel.reconciliation_log
                ORDER BY id DESC LIMIT 1"""
        )
        row = cur.fetchone()
    if row is None:
        return None
    created_at, all_reconciled, rep = row
    return {"ok": True, "at": created_at.isoformat(),
            "all_reconciled": all_reconciled, "report": rep}


def check_and_alert(conn, *, job: str = "daily_job", **report_kwargs) -> dict:
    """Report, record and alert in one step for the daily job."""
    rep = report(conn, **report_kwargs)
    record(conn, rep)
    if not rep["all_reconciled"]:
        bad = [s["store"] for s in rep["stores"] if not s["reconciled"]]
        alert(conn, job,
              "store reconciliation failed: "
              f"{', '.join(bad)} do not match the canonical row count",
              context=rep)
    return rep
