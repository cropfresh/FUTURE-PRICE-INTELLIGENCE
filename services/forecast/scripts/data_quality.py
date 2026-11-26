#!/usr/bin/env python3
"""Data-quality checks for mandi_prices (forecast-overhaul).

Detects: missing dates, duplicate business keys, NULL/invalid prices,
max_price < min_price, negative arrivals, impossible price jumps, and
(empty-source detection is logged by the ingest step).

Writes alerts into job_alerts; exits 1 on error-severity
findings so cron/CI can fail loudly. Read-only against mandi_prices.

Usage: python scripts/data_quality.py [--max-jump-pct 300]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402

ALERTS_DDL = """
CREATE SCHEMA IF NOT EXISTS market_intel;
CREATE TABLE IF NOT EXISTS market_intel.pipeline_alerts (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    check_name   text        NOT NULL,
    severity     text        NOT NULL DEFAULT 'error',  -- 'error' | 'warning'
    detail       jsonb       NOT NULL DEFAULT '{}'::jsonb,
    detected_at  timestamptz NOT NULL DEFAULT now()
);
"""


def record(cur, name, severity, detail):
    cur.execute(
        "INSERT INTO market_intel.pipeline_alerts (check_name, severity, detail) "
        "VALUES (%s, %s, %s::jsonb)",
        (name, severity, __import__("json").dumps(detail)),
    )
    print(f"[{severity}] {name}: {detail}")


def run(max_jump_pct: float) -> int:
    errors = 0
    with connect() as conn, conn.cursor() as cur:
        cur.execute(ALERTS_DDL)

        # 1. Missing dates (a hole longer than 3 days is an error).
        cur.execute("""
            WITH days AS (SELECT generate_series(
                (SELECT min(arrival_date) FROM mandi_prices),
                current_date, '1 day')::date AS d),
            counts AS (SELECT arrival_date d FROM mandi_prices GROUP BY 1)
            SELECT max(d) - min(d) FROM days
            WHERE NOT EXISTS (SELECT 1 FROM counts WHERE counts.d = days.d)""")
        (gap_days,) = cur.fetchone()
        gap_days = int(gap_days or 0)
        if gap_days > 3:
            record(cur, "data_gap", "error", {"missing_run_days": gap_days})
            errors += 1
        elif gap_days > 0:
            record(cur, "data_gap", "warning", {"missing_run_days": gap_days})

        # 2. Duplicate business keys.
        cur.execute("""
            SELECT count(*) FROM (
                SELECT commodity, mandi, variety, grade, arrival_date
                FROM mandi_prices
                GROUP BY 1,2,3,4,5 HAVING count(*) > 1) d""")
        (dups,) = cur.fetchone()
        if dups:
            record(cur, "duplicate_business_keys", "warning", {"groups": dups})

        # 3. NULL / invalid prices.
        cur.execute("""SELECT count(*) FROM mandi_prices
                       WHERE modal_price IS NULL OR modal_price <= 0
                          OR min_price < 0 OR max_price < 0""")
        (bad,) = cur.fetchone()
        if bad:
            record(cur, "invalid_prices", "error", {"rows": bad})
            errors += 1

        # 4. max < min.
        cur.execute("""SELECT count(*) FROM mandi_prices
                       WHERE max_price < min_price""")
        (inv,) = cur.fetchone()
        if inv:
            record(cur, "max_below_min", "warning", {"rows": inv})

        # 5. Negative arrivals (arrivals_tonnes is optional; skip if absent).
        cur.execute("""SELECT exists (
                           SELECT 1 FROM information_schema.columns
                           WHERE table_schema = 'public'
                             AND table_name = 'mandi_prices'
                             AND column_name = 'arrivals_tonnes')""")
        (has_arrivals,) = cur.fetchone()
        if has_arrivals:
            cur.execute("""SELECT count(*) FROM mandi_prices
                           WHERE arrivals_tonnes < 0""")
            (neg,) = cur.fetchone()
            if neg:
                record(cur, "negative_arrivals", "warning", {"rows": neg})

        # 6. Impossible price jumps: > max_jump_pct day-over-day median move.
        cur.execute(f"""
            WITH daily AS (
                SELECT mandi, commodity, arrival_date,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS p
                FROM mandi_prices
                WHERE arrival_date >= current_date - 30
                GROUP BY 1,2,3),
            moves AS (
                SELECT mandi, commodity, arrival_date, p,
                       lag(p) OVER (PARTITION BY mandi, commodity
                                    ORDER BY arrival_date) AS prev
                FROM daily)
            SELECT count(*) FROM moves
            WHERE prev > 0 AND abs(p - prev) / prev > %s""",
            (max_jump_pct / 100.0,))
        (jumps,) = cur.fetchone()
        if jumps:
            record(cur, "price_jump", "warning",
                   {"rows": jumps, "threshold_pct": max_jump_pct})

    return 1 if errors else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-jump-pct", type=float, default=300.0)
    args = ap.parse_args()
    sys.exit(run(args.max_jump_pct))
