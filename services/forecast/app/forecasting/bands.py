"""Quantile bands and parent/child reconciliation (epic-horizon-engine 3.2).

REQ-23: every served pair carries an ordered band P10 <= P50 <= P90, where
P50 is the point forecast. complete_band refuses a missing quantile
(IncompleteBand) and a crossed band (QuantileOrderError) — it never swaps
values to hide a crossing.

REQ-24: reconcile_parents compares each parent-level forecast (district,
state, commodity national) with the sum of its children at the same horizon
and origin against one stated tolerance (RECON_TOLERANCE_PCT of the parent
value). A breach is reported with the parent name, both values and the
difference; nothing is smoothed and no child is overwritten.

Pure module: no database access.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Stated tolerance (REQ-24): 2 % of the parent value, fixed for every run.
RECON_TOLERANCE_PCT = 0.02


class QuantileOrderError(ValueError):
    """P10 <= P50 <= P90 violated (REQ-23): fail loud, never auto-swap."""


class IncompleteBand(ValueError):
    """A pair has no usable P10/P50/P90 band and is not served complete."""


@dataclass(frozen=True)
class Band:
    p10: float
    p50: float
    p90: float

    @property
    def ordered(self) -> bool:
        return self.p10 <= self.p50 <= self.p90

    def as_dict(self) -> dict:
        return {"p10": self.p10, "p50": self.p50, "p90": self.p90}


def complete_band(p10, p50, p90) -> Band:
    """Validate a pair's quantiles and return the ordered band (REQ-23)."""
    values = {"p10": p10, "p50": p50, "p90": p90}
    missing = []
    for name, value in values.items():
        if value is None:
            missing.append(name)
            continue
        try:
            if not math.isfinite(float(value)):
                missing.append(name)
        except (TypeError, ValueError):
            missing.append(name)
    if missing:
        raise IncompleteBand(
            "missing or non-finite quantile(s): " + ", ".join(missing))
    band = Band(float(p10), float(p50), float(p90))
    if not band.ordered:
        raise QuantileOrderError(
            f"crossed quantiles: p10={band.p10} p50={band.p50} "
            f"p90={band.p90}; need P10 <= P50 <= P90")
    return band


def level_of(forecast: dict) -> str:
    """Entity level from the four aggregate ids (commodity -> mandi)."""
    if int(forecast.get("mandi_id", 0)) != 0:
        return "mandi"
    if int(forecast.get("district_id", 0)) != 0:
        return "district"
    if int(forecast.get("state_id", 0)) != 0:
        return "state"
    return "commodity"


def _scope_key(forecast: dict):
    return (int(forecast["commodity_id"]), int(forecast.get("state_id", 0)),
            int(forecast.get("district_id", 0)))


def _parent_label(level, scope) -> str:
    commodity_id, state_id, district_id = scope
    if level == "district":
        return f"district commodity={commodity_id} state={state_id} " \
               f"district={district_id}"
    if level == "state":
        return f"state commodity={commodity_id} state={state_id}"
    return f"commodity={commodity_id}"


def _children_of(parent, level, by_level):
    """Direct children of a parent row: next lower level present, else leaves."""
    commodity_id = int(parent["commodity_id"])
    state_id = int(parent.get("state_id", 0))
    district_id = int(parent.get("district_id", 0))
    mandis = by_level.get("mandi", [])
    districts = by_level.get("district", [])
    states = by_level.get("state", [])
    if level == "district":
        return [x for x in mandis if int(x["commodity_id"]) == commodity_id
                and int(x.get("state_id", 0)) == state_id
                and int(x.get("district_id", 0)) == district_id]
    if level == "state":
        kids = [x for x in districts if int(x["commodity_id"]) == commodity_id
                and int(x.get("state_id", 0)) == state_id]
        if kids:
            return kids
        return [x for x in mandis if int(x["commodity_id"]) == commodity_id
                and int(x.get("state_id", 0)) == state_id]
    kids = [x for x in states if int(x["commodity_id"]) == commodity_id]
    if kids:
        return kids
    kids = [x for x in districts if int(x["commodity_id"]) == commodity_id]
    if kids:
        return kids
    return [x for x in mandis if int(x["commodity_id"]) == commodity_id]


def reconcile_parents(forecasts, *, tolerance=RECON_TOLERANCE_PCT):
    """Check every parent forecast against the sum of its children (REQ-24).

    Returns one report row per parent that has children at the same
    commodity, horizon and origin: parent_level, parent_key, parent_name,
    parent_value, children_value, difference (parent - children),
    tolerance, n_children, reconciled. Breaches are reported, never smoothed.
    """
    rows = [f for f in forecasts if f.get("served", True)]
    groups: dict = {}
    for forecast in rows:
        key = (int(forecast["commodity_id"]),
               int(forecast["horizon_days"]), forecast["origin_date"])
        groups.setdefault(key, []).append(forecast)
    report = []
    for (_, horizon_days, origin_date), group in sorted(
            groups.items(), key=lambda kv: str(kv[0])):
        by_level: dict = {}
        for forecast in group:
            by_level.setdefault(level_of(forecast), []).append(forecast)
        for parent in group:
            level = level_of(parent)
            if level == "mandi":
                continue
            children = _children_of(parent, level, by_level)
            if not children:
                continue
            parent_value = float(parent["p50"])
            children_value = math.fsum(float(c["p50"]) for c in children)
            difference = parent_value - children_value
            if parent_value == 0.0:
                reconciled = difference == 0.0
            else:
                reconciled = abs(difference) <= tolerance * abs(parent_value)
            report.append({
                "parent_level": level,
                "parent_key": {
                    "commodity_id": int(parent["commodity_id"]),
                    "state_id": int(parent.get("state_id", 0)),
                    "district_id": int(parent.get("district_id", 0)),
                },
                "parent_name": (parent.get("name")
                                or _parent_label(level, _scope_key(parent))),
                "horizon_days": int(horizon_days),
                "origin_date": origin_date,
                "parent_value": parent_value,
                "children_value": children_value,
                "difference": difference,
                "tolerance": tolerance,
                "n_children": len(children),
                "reconciled": reconciled,
            })
    return report


def breaches(report):
    """Report rows whose parent differs from its children beyond tolerance."""
    return [row for row in report if not row["reconciled"]]


def _report_key(level, parent_key, horizon_days, origin_date):
    return (level, int(parent_key["commodity_id"]),
            int(parent_key["state_id"]), int(parent_key["district_id"]),
            int(horizon_days), origin_date)


def annotate_reconciliation(forecasts, report):
    """Attach each parent's reconciliation record to its forecast row."""
    by_key = {
        _report_key(row["parent_level"], row["parent_key"],
                    row["horizon_days"], row["origin_date"]): row
        for row in report
    }
    out = []
    for forecast in forecasts:
        row = dict(forecast)
        key = _report_key(level_of(row),
                          {"commodity_id": row["commodity_id"],
                           "state_id": row.get("state_id", 0),
                           "district_id": row.get("district_id", 0)},
                          row["horizon_days"], row["origin_date"])
        record = by_key.get(key)
        row["reconciled"] = bool(record["reconciled"]) if record else False
        row["reconciliation"] = record
        out.append(row)
    return out
