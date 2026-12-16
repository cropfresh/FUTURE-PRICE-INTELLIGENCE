"""Data-health checks and failure alerting (FPI-003).

Two responsibilities:

1. `data_health` — coverage checks on market_intel.mandi_prices: how far behind the feed
   is, the largest gap between arrival dates, and mandi names that differ
   only by spelling/punctuation (which split one mandi's series in two).
2. `alert` / `check_and_alert` — record failures and unhealthy coverage in
   `job_alerts` so an ingest outage is visible (GET /admin/health), not
   buried in a log file.
"""
import datetime as dt
import json
import logging
import os

import psycopg

log = logging.getLogger(__name__)


ALERT_DEDUPE_HOURS = int(os.environ.get("FPI_ALERT_DEDUPE_HOURS", "12"))


def alert(conn: psycopg.Connection, job: str, message: str,
          severity: str = "error", context: dict | None = None,
          dedupe_hours: int | None = None) -> bool:
    """Record an alert, suppressing an identical one inside the window.

    A 15-minute healthcheck re-runs the same checks all day; without damping,
    one hole in the feed wrote the same warning on every pass and buried the
    real alerts. Suppression is on (job, severity, message) — a different
    message always records. `dedupe_hours=0` disables suppression.
    Returns True when a row was written.
    """
    window = ALERT_DEDUPE_HOURS if dedupe_hours is None else dedupe_hours
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO job_alerts (job, severity, message, context)
               SELECT %s, %s, %s, %s
                WHERE %s::int <= 0 OR NOT EXISTS (
                      SELECT 1 FROM job_alerts
                       WHERE job = %s AND severity = %s AND message = %s
                         AND created_at > now() - make_interval(hours => %s::int))""",
            (job, severity, message, json.dumps(context or {}),
             window, job, severity, message, window),
        )
        return cur.rowcount > 0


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
                          count(DISTINCT (commodity_name, market_name))
                   FROM market_intel.mandi_prices
                   WHERE commodity_name = %s AND market_name = %s
                     AND modal_price IS NOT NULL""",
                (commodity, mandi),
            )
        else:
            cur.execute(
                """SELECT max(arrival_date), min(arrival_date), count(*),
                          count(DISTINCT (commodity_name, market_name))
                   FROM market_intel.mandi_prices WHERE modal_price IS NOT NULL"""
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
                       FROM (SELECT DISTINCT arrival_date
                             FROM market_intel.mandi_prices
                             WHERE commodity_name = %s AND market_name = %s) d
                   ) g""",
                (commodity, mandi),
            )
        else:
            cur.execute(
                """SELECT max(gap) FROM (
                       SELECT arrival_date
                            - lag(arrival_date) OVER (ORDER BY arrival_date) AS gap
                       FROM (SELECT DISTINCT arrival_date
                             FROM market_intel.mandi_prices
                             WHERE arrival_date >= current_date - interval '180 days') d
                   ) g"""
            )
        max_gap = cur.fetchone()[0]
        # Mandi names that differ only by spacing/punctuation/case: the same
        # market entered two ways, which splits its series in two.
        cur.execute(
            """SELECT lower(regexp_replace(market_name, '[^a-zA-Z0-9]', '', 'g')) AS norm,
                      array_agg(DISTINCT market_name)
               FROM market_intel.commodity_mandi_data_quality
               GROUP BY 1 HAVING count(DISTINCT market_name) > 1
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


def field_population(conn: psycopg.Connection) -> dict:
    """OKR-2: how many scored rows carry percent error, bias, direction, bucket.

    `all_four` counts rows where every field is present — not the smallest of
    the four counts, which would overstate the share whenever two fields are
    missing on different rows.
    """
    with conn.cursor() as cur:
        cur.execute(
            """SELECT count(*) AS scored_rows,
                      count(*) FILTER (WHERE pct_error IS NOT NULL)
                          AS with_pct_error,
                      count(*) FILTER (WHERE bias_pct IS NOT NULL)
                          AS with_bias,
                      count(*) FILTER (WHERE direction_correct IS NOT NULL)
                          AS with_direction,
                      count(*) FILTER (WHERE horizon_bucket IS NOT NULL)
                          AS with_bucket,
                      count(*) FILTER (
                          WHERE pct_error IS NOT NULL AND bias_pct IS NOT NULL
                            AND direction_correct IS NOT NULL
                            AND horizon_bucket IS NOT NULL) AS all_four
                 FROM public.forecast_evaluations""")
        row = cur.fetchone()
    scored, pct, bias, direction, bucket, all_four = row
    return {
        "scored_rows": scored,
        "with_pct_error": pct,
        "with_bias": bias,
        "with_direction": direction,
        "with_bucket": bucket,
        "all_four": all_four,
        "all_four_share": (all_four / scored) if scored else None,
    }


def record_field_population(conn: psycopg.Connection) -> dict:
    """Log this run's four-field population and return the counts."""
    p = field_population(conn)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_intel.evaluation_quality_log
                   (scored_rows, with_pct_error, with_bias, with_direction,
                    with_bucket, all_four, all_four_share)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (p["scored_rows"], p["with_pct_error"], p["with_bias"],
             p["with_direction"], p["with_bucket"], p["all_four"],
             p["all_four_share"] or 0))
    return p


def continuity_indicator(conn: psycopg.Connection, detail: bool = True) -> dict:
    """OKR-3 / REQ-09: the top-200 series against the 24-of-26-month bar.

    Reads the matview the daily job refreshes, never the raw view: the health
    read is polled every 15 minutes and the view aggregates the whole store.
    `unclassed_gap_days` is the residue — missing days inside the top-200
    series that only the ledger's conservative default classed, shown as a
    number (zero when none) instead of being hidden. `detail=False` drops the
    per-series `worst` list for public reads (GET /admin/health returns
    aggregates only, AGENTS §6.5).
    """
    with conn.cursor() as cur:
        cur.execute(
            """SELECT count(*), count(*) FILTER (WHERE meets_continuity_slo),
                      coalesce(max(months_in_window), 26),
                      coalesce(max(months_required), 24)
                 FROM market_intel.continuity_sli_top200""")
        series, passing, months_window, months_required = cur.fetchone()
        cur.execute(
            """SELECT coalesce(sum(g.gap_days), 0)
                 FROM market_intel.calendar_gaps g
                 JOIN market_intel.continuity_sli_top200 s
                   ON s.state_name = g.state_name
                  AND s.district_name = g.district_name
                  AND s.market_name = g.market_name
                  AND s.commodity_name = g.commodity_name
                WHERE g.evidence = 'no_request_evidence'""")
        (unclassed,) = cur.fetchone()
        worst = []
        if detail:
            cur.execute(
                """SELECT commodity_name, market_name, months_present,
                          months_spanned
                     FROM market_intel.continuity_sli_top200
                    WHERE NOT meets_continuity_slo
                    ORDER BY months_present, months_spanned DESC
                    LIMIT 5""")
            worst = [
                {"commodity": c, "market": m, "months_present": p,
                 "months_spanned": s}
                for c, m, p, s in cur.fetchall()
            ]
    passing = passing or 0
    result = {
        "ok": True,
        "series": series or 0,
        "passing": passing,
        "sli": round(passing / series, 4) if series else 0.0,
        "months_window": int(months_window),
        "months_required": int(months_required),
        "unclassed_gap_days": int(unclassed),
    }
    if detail:
        result["worst"] = worst
    return result
