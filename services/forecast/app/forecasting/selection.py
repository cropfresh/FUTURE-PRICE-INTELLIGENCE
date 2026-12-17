"""Serving/backtest pair selection.

The daily job and the backtest both need the busiest pairs that can actually
be forecast. Counting raw rows is misleading: a new mandi with many varieties
but a handful of arrival dates can crowd out pairs with months of history.
Count distinct arrival days instead, and require enough history for the
backtest (MIN_TRAIN 30 + HORIZON 7 in scripts/backtest.py).

Story 3.3 (REQ-25/26) adds out-of-time champion selection per (entity,
horizon): champion = lowest median MAPE on the paired walk-forward fold rows
of benchmark.score_series; a pair whose best candidate does not beat naive is
served the baseline with that choice recorded (not an error); every record
carries the fold set and error it won on. The registry lives in
backtests.horizon_champions, keyed like backtests.horizon_forecasts so
coverage joins directly.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import statistics

from baselines import models as baselines
from . import bands, benchmark, serve
from .horizons import SUPPORTED_HORIZONS, require_horizon, series_until

MIN_DAYS = 37


def top_pairs(cur, limit: int, commodity: str | None = None,
              recent_days: int | None = None) -> list[tuple]:
    """Return [(commodity, mandi, recent_days)] ranked by recent activity."""
    where = ["modal_price IS NOT NULL", "modal_price > 0"]
    params: list = []
    if commodity:
        where.append("commodity = %s")
        params.append(commodity)
    recent = "true"
    if recent_days:
        recent = (f"arrival_date >= current_date - interval "
                  f"'{int(recent_days)} days'")
    cond = " AND ".join(where)
    cur.execute(
        f"""SELECT commodity_name AS commodity, market_name AS mandi,
                   count(DISTINCT arrival_date) FILTER (WHERE {recent})
                       AS recent_days
            FROM market_intel.mandi_prices
            WHERE {cond}
            GROUP BY 1, 2
            HAVING count(DISTINCT arrival_date) >= {MIN_DAYS}
               AND count(DISTINCT arrival_date) FILTER (WHERE {recent}) > 0
            ORDER BY recent_days DESC, count(DISTINCT arrival_date) DESC
            LIMIT %s""",
        params + [limit],
    )
    return cur.fetchall()


# ----------------------------------------------------- champion selection

# Candidate families in the benchmark's paired rows (story 3.1).
CANDIDATES = benchmark.MODEL_NAMES
BASELINE_NAMES = ("naive", "seasonal_naive")
# Stated tie rule (REQ-25): equal median MAPE prefers the simpler baseline in
# this fixed order — never dict insertion order. A direct tie with naive is
# baseline-served (REQ-26: direct did not beat naive).
TIE_ORDER = ("naive", "seasonal_naive", "direct_lgbm")

COVERAGE_KEYS = ("commodity_id", "state_id", "district_id", "mandi_id",
                 "horizon_days", "origin_date")


class ChampionError(ValueError):
    """Selection cannot record a champion (no scored candidate evidence)."""


def _tie_rank(model: str):
    if model in TIE_ORDER:
        return (0, TIE_ORDER.index(model), model)
    return (1, 0, model)


def _median_mape(rows, model: str):
    apes = []
    for row in rows:
        actual = float(row["actual"])
        if actual < benchmark.MIN_SCORING_PRICE:
            continue
        pred = row["preds"].get(model)
        if pred is None:
            continue
        apes.append(abs(float(pred) - actual) / actual)
    if not apes:
        return None
    return statistics.median(apes) * 100.0


def series_stats(rows) -> dict:
    """Per-candidate median MAPE (%) over one pair's paired fold rows."""
    out = {}
    for model in CANDIDATES:
        value = _median_mape(rows, model)
        if value is not None:
            out[model] = value
    return out


def choose_champion(per_model: dict) -> dict:
    """Pick the lowest-median-MAPE candidate; ties follow TIE_ORDER (REQ-25).

    per_model: {candidate: median MAPE %}. Returns champion, mape, naive_mape,
    baseline_served, reason and per_model. A baseline champion sets
    baseline_served=True and names the best losing non-baseline candidate in
    the reason (REQ-26) — a served outcome, never an error.
    """
    candidates = {name: float(value)
                  for name, value in per_model.items()
                  if value is not None and math.isfinite(float(value))}
    if not candidates:
        raise ChampionError("no candidate produced a finite median MAPE")
    if "naive" not in candidates:
        raise ChampionError("naive baseline error is required (REQ-26)")
    champion = min(candidates,
                   key=lambda name: (candidates[name], _tie_rank(name)))
    mape = candidates[champion]
    naive_mape = candidates["naive"]
    baseline_served = champion in BASELINE_NAMES
    non_baseline = [name for name in candidates
                    if name not in BASELINE_NAMES]
    best_non_baseline = (min(non_baseline, key=lambda name: (
        candidates[name], _tie_rank(name))) if non_baseline else None)
    if baseline_served:
        if best_non_baseline is not None:
            reason = (
                f"no candidate beat the baseline: best non-baseline "
                f"{best_non_baseline} median MAPE "
                f"{candidates[best_non_baseline]:.4f}% vs naive "
                f"{naive_mape:.4f}%; serving {champion}")
        else:
            reason = (f"no non-baseline candidate scored; serving {champion} "
                      f"(median MAPE {mape:.4f}%)")
    else:
        reason = (f"lowest median MAPE on out-of-time folds: {champion} "
                  f"{mape:.4f}% vs naive {naive_mape:.4f}%")
    return {"champion": champion, "mape": mape, "naive_mape": naive_mape,
            "baseline_served": baseline_served, "reason": reason,
            "per_model": candidates}


def select_series(label, dates, prices, folds,
                  horizons=SUPPORTED_HORIZONS) -> list[dict]:
    """Champion records per horizon for one series on out-of-time folds.

    Reuses benchmark.score_series paired rows (identical folds and points for
    every candidate, INV-2); every record carries the fold set and error it
    won on (REQ-25). Folds whose target actual is unobserved are skipped.
    """
    rows = benchmark.score_series(label, dates, prices, folds, horizons)
    records = []
    for horizon in horizons:
        hrows = [r for r in rows if int(r["horizon"]) == int(horizon)]
        scored = [r for r in hrows
                  if float(r["actual"]) >= benchmark.MIN_SCORING_PRICE]
        if not scored:
            continue
        per_model = series_stats(scored)
        if not per_model:
            continue
        chosen = choose_champion(per_model)
        champion = chosen["champion"]
        fold_set = sorted({r["origin"].isoformat() for r in scored})
        chosen.update({
            "series": label,
            "horizon_days": int(horizon),
            "fold_set": fold_set,
            "fold_count": len(fold_set),
            "n_obs": len(scored),
            "fold_errors": [float(r["actual"]) - float(r["preds"][champion])
                            for r in scored],
        })
        records.append(chosen)
    return records


def _percentile(sorted_values, pct: float) -> float:
    if len(sorted_values) == 1:
        return sorted_values[0]
    pos = (len(sorted_values) - 1) * pct / 100.0
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_values[lo]
    frac = pos - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def residual_band(point, errors) -> bands.Band:
    """Baseline-served band around `point` from out-of-time fold errors.

    Baselines are point-only (model-portfolio §2); q10/q90 of the winning
    baseline's signed fold errors (actual - prediction) set the band, clamped
    at the point so P10 <= P50 <= P90 holds by construction.
    """
    ordered = sorted(float(e) for e in errors)
    if not ordered:
        raise ChampionError(
            "baseline-served band needs the scored fold errors")
    point = float(point)
    q10 = _percentile(ordered, 10)
    q90 = _percentile(ordered, 90)
    p10 = min(point + q10, point)
    p90 = max(point + q90, point)
    return bands.complete_band(p10, point, p90)


def served_forecast(dates, prices, horizon, origin, record, *, entity):
    """Build the served pair row for a champion record (REQ-25/26).

    entity: {commodity_id, state_id?, district_id?, mandi_id?, name?}.
    Direct champion -> the story-3.2 quantile band unchanged.
    Baseline champion -> p50 = baselines.predict(champion, prefix, origin,
    horizon), band from that baseline's scored fold errors (residual_band).
    """
    require_horizon(horizon)
    champion = record["champion"]
    row_entity = {
        "commodity_id": int(entity["commodity_id"]),
        "state_id": int(entity.get("state_id", 0)),
        "district_id": int(entity.get("district_id", 0)),
        "mandi_id": int(entity.get("mandi_id", 0)),
        "horizon_days": int(horizon),
        "origin_date": origin,
        "name": entity.get("name", ""),
    }
    if champion not in BASELINE_NAMES:
        return serve.serve_pair(
            dates, prices, horizon, origin,
            commodity_id=row_entity["commodity_id"],
            state_id=row_entity["state_id"],
            district_id=row_entity["district_id"],
            mandi_id=row_entity["mandi_id"],
            name=row_entity["name"])
    prefix_d, prefix_p = series_until(dates, prices, origin)
    pred = baselines.predict(champion, list(zip(prefix_d, prefix_p)),
                             origin, horizon)
    if pred is None:
        return {**row_entity, "served": False,
                "reason": f"insufficient_band: baseline {champion} "
                          "produced no forecast at origin"}
    band = residual_band(float(pred), record.get("fold_errors") or [])
    return {
        **row_entity, "served": True,
        "target_date": origin + dt.timedelta(days=int(horizon)),
        **band.as_dict(),
    }


# ----------------------------------------------------- champion registry

def write_champions(conn, run_id, records) -> int:
    """Upsert champion records under one backtests run (REQ-25/26).

    Each record carries the pair keys (commodity/state/district/mandi ids,
    horizon_days, origin_date) and the selection evidence.
    """
    rows = []
    for rec in records:
        rows.append({
            "run_id": run_id,
            "commodity_id": int(rec["commodity_id"]),
            "state_id": int(rec.get("state_id", 0)),
            "district_id": int(rec.get("district_id", 0)),
            "mandi_id": int(rec.get("mandi_id", 0)),
            "horizon_days": int(rec["horizon_days"]),
            "origin_date": rec["origin_date"],
            "champion": rec["champion"],
            "mape": float(rec["mape"]),
            "naive_mape": float(rec["naive_mape"]),
            "fold_count": int(rec["fold_count"]),
            "fold_set": json.dumps(list(rec["fold_set"])),
            "n_obs": int(rec["n_obs"]),
            "fold_errors": json.dumps([float(e) for e in
                                       (rec.get("fold_errors") or [])]),
            "baseline_served": bool(rec.get("baseline_served", False)),
            "reason": rec["reason"],
            "per_model": json.dumps(rec.get("per_model"), sort_keys=True),
        })
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO backtests.horizon_champions
                   (run_id, commodity_id, state_id, district_id, mandi_id,
                    horizon_days, origin_date, champion, mape, naive_mape,
                    fold_count, fold_set, n_obs, fold_errors, baseline_served,
                    reason, per_model)
               VALUES (%(run_id)s, %(commodity_id)s, %(state_id)s,
                       %(district_id)s, %(mandi_id)s, %(horizon_days)s,
                       %(origin_date)s, %(champion)s, %(mape)s,
                       %(naive_mape)s, %(fold_count)s, %(fold_set)s,
                       %(n_obs)s, %(fold_errors)s, %(baseline_served)s,
                       %(reason)s, %(per_model)s)
               ON CONFLICT (run_id, commodity_id, state_id, district_id,
                            mandi_id, origin_date, horizon_days) DO UPDATE SET
                   champion = EXCLUDED.champion,
                   mape = EXCLUDED.mape,
                   naive_mape = EXCLUDED.naive_mape,
                   fold_count = EXCLUDED.fold_count,
                   fold_set = EXCLUDED.fold_set,
                   n_obs = EXCLUDED.n_obs,
                   fold_errors = EXCLUDED.fold_errors,
                   baseline_served = EXCLUDED.baseline_served,
                   reason = EXCLUDED.reason,
                   per_model = EXCLUDED.per_model,
                   selected_at = now()""",
            rows)
    return len(rows)


LOAD_COLUMNS = ("commodity_id", "state_id", "district_id", "mandi_id",
                "horizon_days", "origin_date", "champion", "mape",
                "naive_mape", "fold_count", "fold_set", "n_obs",
                "fold_errors", "baseline_served", "reason", "per_model")


def load_champions(conn, run_id) -> list[dict]:
    """Read back a run's champion registry rows."""
    result = conn.execute(
        """SELECT commodity_id, state_id, district_id, mandi_id,
                  horizon_days, origin_date, champion, mape, naive_mape,
                  fold_count, fold_set, n_obs, fold_errors, baseline_served,
                  reason, per_model
             FROM backtests.horizon_champions
            WHERE run_id = %s
            ORDER BY commodity_id, state_id, district_id, mandi_id,
                     horizon_days, origin_date""",
        (run_id,)).fetchall()
    rows = []
    for values in result:
        row = dict(zip(LOAD_COLUMNS, values))
        for key in ("fold_set", "fold_errors", "per_model"):
            if isinstance(row[key], str):
                row[key] = json.loads(row[key])
        rows.append(row)
    return rows


def coverage_summary(served_pairs, champion_pairs) -> dict:
    """Share of served pairs carrying a champion (OKR-6)."""
    served = list(served_pairs)
    championed = set(champion_pairs)
    covered = [key for key in served if key in championed]
    missing = [key for key in served if key not in championed]
    share = (len(covered) / len(served)) if served else None
    coverage_pct = round(100.0 * share, 2) if share is not None else None
    return {"served_pairs": len(served), "with_champion": len(covered),
            "share": share, "coverage_pct": coverage_pct,
            "missing": missing}


def champion_coverage(conn, run_id) -> dict:
    """Join served pairs to the champion registry for one run."""
    key_cols = """SELECT commodity_id, state_id, district_id, mandi_id,
                         horizon_days, origin_date
                    FROM %s
                   WHERE run_id = %%s
                   ORDER BY commodity_id, state_id, district_id, mandi_id,
                            horizon_days, origin_date"""
    served = [tuple(row) for row in conn.execute(
        key_cols % "backtests.horizon_forecasts", (run_id,)).fetchall()]
    championed = [tuple(row) for row in conn.execute(
        key_cols % "backtests.horizon_champions", (run_id,)).fetchall()]
    summary = coverage_summary(served, championed)
    summary["missing"] = [dict(zip(COVERAGE_KEYS, key))
                          for key in summary["missing"]]
    return summary
