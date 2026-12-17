"""Serve ordered quantile bands and persist them (epic-horizon-engine 3.2).

serve_pair fits the horizon engine on the series prefix dated <= origin
(INV-2), predicts P10/P50/P90 and validates the ordered band (REQ-23). A
series too short for the horizon, or a missing quantile, is reported unserved
(never written as complete); crossed quantiles raise QuantileOrderError.

write_forecasts upserts only into backtests.horizon_forecasts (the run header
comes from baselines.persist.write_run, delivered with persist.ensure_schema);
reconciliation records the parent-vs-children check on each parent row so the
accuracy table can separate reconciled from unreconciled forecasts
(model-portfolio.md section 5). Nothing here touches settlement, commission,
margin or payment logic (INV-4).
"""

from __future__ import annotations

import datetime as dt
import json

from . import bands, horizons

LOAD_COLUMNS = (
    "commodity_id", "state_id", "district_id", "mandi_id", "horizon_days",
    "origin_date", "target_date", "p10", "p50", "p90", "reconciled",
    "reconciliation",
)


def serve_pair(dates, prices, horizon, origin, *, commodity_id, state_id=0,
               district_id=0, mandi_id=0, name=""):
    """Serve one entity's ordered band at origin + horizon, or report unserved.

    Crossed quantiles raise QuantileOrderError (REQ-23, never auto-swap); a
    short series or missing quantile returns served=False with a reason.
    """
    horizons.require_horizon(horizon)
    prefix_d, prefix_p = horizons.series_until(dates, prices, origin)
    entity = {
        "commodity_id": int(commodity_id), "state_id": int(state_id),
        "district_id": int(district_id), "mandi_id": int(mandi_id),
        "horizon_days": int(horizon), "origin_date": origin, "name": name,
    }
    try:
        engine = horizons.HorizonEngine(horizon).fit(prefix_d, prefix_p)
        p10, p50, p90 = engine.predict_quantiles(prefix_d, prefix_p, origin)
        band = bands.complete_band(p10, p50, p90)
    except horizons.InsufficientHistory as exc:
        return {**entity, "served": False,
                "reason": f"insufficient_band: {exc}"}
    except bands.IncompleteBand as exc:
        return {**entity, "served": False,
                "reason": f"insufficient_band: {exc}"}
    return {
        **entity, "served": True,
        "target_date": origin + dt.timedelta(days=int(horizon)),
        **band.as_dict(),
    }


def serve_many(entities, horizon, origin):
    """Serve a batch of entity series at one horizon and origin (REQ-23/24).

    entities: [{dates, prices, commodity_id, state_id?, district_id?,
    mandi_id?, name?}]. Returns served rows annotated with their
    reconciliation record (ready for write_forecasts), the unserved reports,
    and the reconciliation report with its breaches.
    """
    served, unserved = [], []
    for entity in entities:
        result = serve_pair(
            entity["dates"], entity["prices"], horizon, origin,
            commodity_id=entity["commodity_id"],
            state_id=entity.get("state_id", 0),
            district_id=entity.get("district_id", 0),
            mandi_id=entity.get("mandi_id", 0),
            name=entity.get("name", ""))
        (served if result["served"] else unserved).append(result)
    report = bands.reconcile_parents(served)
    return {"served": bands.annotate_reconciliation(served, report),
            "unserved": unserved, "reconciliation": report,
            "breaches": bands.breaches(report)}


def write_forecasts(conn, run_id, forecasts):
    """Upsert served bands under one backtests run; validate before writing."""
    rows = []
    for forecast in forecasts:
        if not forecast.get("served", True):
            raise ValueError(f"cannot persist an unserved pair: {forecast}")
        band = bands.complete_band(
            forecast["p10"], forecast["p50"], forecast["p90"])
        origin_date = forecast["origin_date"]
        horizon_days = int(forecast["horizon_days"])
        record = forecast.get("reconciliation")
        rows.append({
            "run_id": run_id,
            "commodity_id": int(forecast["commodity_id"]),
            "state_id": int(forecast.get("state_id", 0)),
            "district_id": int(forecast.get("district_id", 0)),
            "mandi_id": int(forecast.get("mandi_id", 0)),
            "horizon_days": horizon_days,
            "origin_date": origin_date,
            "target_date": (forecast.get("target_date") or
                            origin_date + dt.timedelta(days=horizon_days)),
            "p10": band.p10, "p50": band.p50, "p90": band.p90,
            "reconciled": bool(forecast.get("reconciled", False)),
            "reconciliation": (json.dumps(record, sort_keys=True,
                                          default=str)
                               if record is not None else None),
        })
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO backtests.horizon_forecasts
                   (run_id, commodity_id, state_id, district_id, mandi_id,
                    horizon_days, origin_date, target_date, p10, p50, p90,
                    reconciled, reconciliation)
               VALUES (%(run_id)s, %(commodity_id)s, %(state_id)s,
                       %(district_id)s, %(mandi_id)s, %(horizon_days)s,
                       %(origin_date)s, %(target_date)s, %(p10)s, %(p50)s,
                       %(p90)s, %(reconciled)s, %(reconciliation)s)
               ON CONFLICT (run_id, commodity_id, state_id, district_id,
                            mandi_id, origin_date, horizon_days) DO UPDATE SET
                   target_date = EXCLUDED.target_date,
                   p10 = EXCLUDED.p10,
                   p50 = EXCLUDED.p50,
                   p90 = EXCLUDED.p90,
                   reconciled = EXCLUDED.reconciled,
                   reconciliation = EXCLUDED.reconciliation,
                   generated_at = now()""",
            rows)
    return len(rows)


def load_forecasts(conn, run_id):
    """Read back a run's served bands, ordered for deterministic reports."""
    result = conn.execute(
        """SELECT commodity_id, state_id, district_id, mandi_id, horizon_days,
                  origin_date, target_date, p10, p50, p90, reconciled,
                  reconciliation
             FROM backtests.horizon_forecasts
            WHERE run_id = %s
            ORDER BY commodity_id, state_id, district_id, mandi_id,
                     horizon_days, origin_date""",
        (run_id,)).fetchall()
    rows = []
    for values in result:
        row = dict(zip(LOAD_COLUMNS, values))
        record = row["reconciliation"]
        if isinstance(record, str):
            row["reconciliation"] = json.loads(record)
        rows.append(row)
    return rows
