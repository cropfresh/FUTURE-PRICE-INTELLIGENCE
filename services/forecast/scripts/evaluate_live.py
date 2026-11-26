#!/usr/bin/env python3
"""Live monitoring: compare served forecasts with actuals once actuals arrive.

Run by the daily job after ingestion (and safe to run standalone):

    python scripts/evaluate_live.py

For every price_forecasts row whose forecast_for_date has an actual price in
market_intel.mandi_prices and is not yet evaluated today, appends a row to
market_intel.forecast_actuals with absolute/signed % error and direction
correctness. Aggregate live metrics (MAPE, median APE, directional accuracy,
bias, counts) are printed and returned as JSON for the API/dashboard.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402

SQL = """
WITH actual AS (
    SELECT commodity, mandi, arrival_date,
           avg(modal_price)::numeric AS actual_price
    FROM mandi_prices
    WHERE modal_price > 0
    GROUP BY 1, 2, 3
)
SELECT pf.commodity, pf.mandi, pf.forecast_for_date, pf.horizon_days,
       pf.model, pf.model_version, pf.forecast_price,
       a.actual_price,
       abs(pf.forecast_price - a.actual_price) / a.actual_price,
       (pf.forecast_price - a.actual_price) / a.actual_price
FROM price_forecasts pf
JOIN actual a
  ON a.commodity = pf.commodity AND a.mandi = pf.mandi
 AND a.arrival_date = pf.forecast_for_date
LEFT JOIN forecast_actuals fa
  ON fa.commodity = pf.commodity AND fa.mandi = pf.mandi
 AND fa.forecast_for_date = pf.forecast_for_date
 AND fa.horizon_days = pf.horizon_days
 AND fa.model_version IS NOT DISTINCT FROM pf.model_version
 AND fa.evaluated_at::date = current_date
WHERE fa.id IS NULL
"""


def run() -> dict:
    inserted = 0
    with connect() as conn, conn.cursor() as cur:
        cur.execute(SQL)
        rows = cur.fetchall()
        for (c, m, d, h, model, mv, fp, ap, ape, spe) in rows:
            prev = None  # previous close looked up per pair below
            cur.execute(
                """SELECT modal_price FROM mandi_prices
                   WHERE commodity=%s AND mandi=%s AND arrival_date<%s
                   ORDER BY arrival_date DESC LIMIT 1""",
                (c, m, d),
            )
            r = cur.fetchone()
            prev = float(r[0]) if r else None
            direction = None if prev in (None, 0) else (ap > prev) == (fp > prev)
            cur.execute(
                """INSERT INTO forecast_actuals
                       (commodity, mandi, forecast_for_date, horizon_days, model,
                        model_version, forecast_price, actual_price, previous_close,
                        abs_pct_error, signed_pct_error, direction_correct)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (c, m, d, h, model, mv, fp, ap, prev, ape, spe, direction),
            )
            inserted += 1
        cur.execute("SELECT 1")  # keep-alive no-op before aggregates
        cur.execute("""
            SELECT count(*),
                   avg(abs_pct_error), percentile_cont(0.5) WITHIN GROUP (ORDER BY abs_pct_error),
                   avg(signed_pct_error),
                   avg(CASE WHEN direction_correct THEN 1.0 ELSE 0.0 END)
            FROM forecast_actuals""")
        n, mape, medape, bias, diracc = cur.fetchone()
        summary = {
            "evaluated_total": n,
            "live_mape": round(float(mape) * 100, 2) if mape is not None else None,
            "median_ape": round(float(medape) * 100, 2) if medape is not None else None,
            "bias": round(float(bias) * 100, 2) if bias is not None else None,
            "directional_accuracy": round(float(diracc) * 100, 2) if diracc is not None else None,
            "inserted_today": inserted,
        }
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    run()
