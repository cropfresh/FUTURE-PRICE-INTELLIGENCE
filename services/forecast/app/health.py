"""Data-health checks and failure alerting (FPI-003).

Two responsibilities:

1. `data_health` — coverage checks on mandi_prices: how far behind the feed
   is, the largest gap between arrival dates, and mandi names that differ
   only by spelling/punctuation (which split one mandi's series in two).
2. `alert` / `check_and_alert` — record failures and unhealthy coverage in
   `job_alerts` so an ingest outage is visible (GET /admin/health), not
   buried in a log file.
"""
import datetime as dt
import json
import logging

import psycopg

log = logging.getLogger(__name__)


def alert(conn: psycopg.Connection, job: str, message: str,
          severity: str = "error", context: dict | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO job_alerts (job, severity, message, context)
               VALUES (%s, %s, %s, %s)""",
            (job, severity, message, json.dumps(context or {})),
        )


def data_health(conn: psycopg.Connection, stale_days: int = 2,
                max_gap_days: int = 3, commodity: str | None = None,
                mandi: str | None = None) -> dict:
    """Coverage summary. `days_behind` > stale_days or `max_gap_days` above
    threshold means the feed stopped (the April–November hole class).

    With both `commodity` and `mandi`, scope coverage and gap checks to that
    single pair (per-pair drill-down); default is the whole-feed view.
    """
    scoped = commodity is not None and mandi is not None
    with conn.cursor() as cur:
        if scoped:
            cur.execute(
                """SELECT max(arrival_date), min(arrival_date), count(*),
                          count(DISTINCT (commodity, mandi))
                   FROM mandi_prices
                   WHERE commodity = %s AND mandi = %s
                     AND modal_price IS NOT NULL""",
                (commodity, mandi),
            )
        else:
            cur.execute(
                """SELECT max(arrival_date), min(arrival_date), count(*),
                          count(DISTINCT (commodity, mandi))
                   FROM mandi_prices WHERE modal_price IS NOT NULL"""
            )
        latest, earliest, rows, pairs = cur.fetchone()
        # Largest gap between consecutive arrival dates anywhere in the feed
        # over the trailing 180 days (whole-feed view; per-pair gaps are noisy
        # because mandis do not report every day).
        if scoped:
            cur.execute(
                """SELECT max(gap) FROM (
                       SELECT arrival_date
                            - lag(arrival_date) OVER (ORDER BY arrival_date) AS gap
                       FROM (SELECT DISTINCT arrival_date FROM mandi_prices
                             WHERE commodity = %s AND mandi = %s) d
                   ) g""",
                (commodity, mandi),
            )
        else:
            cur.execute(
                """SELECT max(gap) FROM (
                       SELECT arrival_date
                            - lag(arrival_date) OVER (ORDER BY arrival_date) AS gap
                       FROM (SELECT DISTINCT arrival_date FROM mandi_prices
                             WHERE arrival_date >= current_date - interval '180 days') d
                   ) g"""
            )
        max_gap = cur.fetchone()[0]
        # Mandi names that differ only by spacing/punctuation/case: the same
        # market entered two ways, which splits its series in two.
        cur.execute(
            """SELECT lower(regexp_replace(mandi, '[^a-zA-Z0-9]', '', 'g')) AS norm,
                      array_agg(DISTINCT mandi)
               FROM mandi_prices
               GROUP BY 1 HAVING count(DISTINCT mandi) > 1
               ORDER BY 1 LIMIT 50"""
        )
        dupes = [{"normalized": norm, "spellings": spellings}
                 for norm, spellings in cur.fetchall()]
    days_behind = (dt.date.today() - latest).days if latest else None
    return {
        "latest_arrival_date": latest and latest.isoformat(),
        "earliest_arrival_date": earliest and earliest.isoformat(),
        "rows": rows,
        "pairs": pairs,
        "days_behind": days_behind,
        "max_gap_days": int(max_gap) if max_gap is not None else None,
        "duplicate_mandi_names": dupes,
        "stale": bool(days_behind is None or days_behind > stale_days),
        "gap_alert": bool(max_gap is not None and int(max_gap) > max_gap_days),
    }


def check_and_alert(conn: psycopg.Connection, stale_days: int = 2,
                    max_gap_days: int = 3) -> dict:
    """Run the checks; write a warning row when coverage looks broken."""
    health = data_health(conn, stale_days, max_gap_days)
    problems = []
    if health["days_behind"] is None:
        problems.append("mandi_prices is empty")
    elif health["stale"]:
        problems.append(f"no new arrivals for {health['days_behind']} days "
                        f"(latest {health['latest_arrival_date']})")
    if health["gap_alert"]:
        problems.append(f"{health['max_gap_days']}-day hole in arrival dates")
    if health["duplicate_mandi_names"]:
        problems.append(f"{len(health['duplicate_mandi_names'])} mandi names "
                        "differ only by spelling")
    if problems:
        alert(conn, "data_health", "; ".join(problems),
              severity="warning", context=health)
        log.warning("data health: %s", "; ".join(problems))
    return {**health, "problems": problems}
