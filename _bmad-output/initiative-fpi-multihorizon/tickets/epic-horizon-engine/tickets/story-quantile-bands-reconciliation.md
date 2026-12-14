---
tracker_id: ""
id: 2
type: story
title: "Every served pair carries P10 to P90 and reconciles to its parent aggregate"
parent: "epic-horizon-engine"
covers: ["REQ-23", "REQ-24"]
okrs: []
invariants: ["INV-2", "INV-4"]
context: ["services/forecast/app/forecasting/engine.py", "_bmad-output/initiative-fpi-multihorizon/api-contract.md"]
after: [1]
assignee: ""
refined: true
hitl: false
risk: high
---

# Every served pair carries P10 to P90 and reconciles to its parent aggregate

## Description

Every served entity and horizon emits a point forecast with P10 and P90 quantiles ordered around it, and entity forecasts reconcile to their district and commodity aggregates within a stated tolerance.

## Requirements

- **REQ-23 — Emit the point forecast:** WHEN the engine serves a pair, the engine shall emit a point forecast for that entity and horizon.
- **REQ-23 — Emit P10 and P90:** WHEN the engine serves a pair, the engine shall emit a P10 and a P90 forecast alongside the point forecast.
- **REQ-23 — Ordered band:** WHEN the engine writes a pair's quantiles, the engine shall order them P10, then the point, then P90.
- **REQ-23 — No pair without a band:** IF a pair has no quantile output, THEN the engine shall not serve that pair as complete.
- **REQ-24 — Reconcile to the parent:** WHEN the engine writes entity forecasts, the engine shall reconcile them to their district and commodity aggregates.
- **REQ-24 — Stated tolerance:** WHEN reconciliation runs, the engine shall compare the parent aggregate to its children against a stated tolerance.
- **REQ-24 — Report the breach:** IF a parent differs from its children beyond the tolerance, THEN the engine shall report the parent, the two values and the difference.

## Invariants & Boundaries

- Binding invariants: `INV-2` (no quantile is computed from a value dated after the origin), `INV-4` (a band is advisory and never reaches settlement, commission, margin or payment logic)
- Must not change: the tolerance is written down, not tuned per run to make a breach disappear.
- Must not change: a breach is reported, not silently smoothed — a reconciled parent is not produced by overwriting a child.
- Sibling boundary: the served read that presents these bands is epic-api-contract story 1; this story writes them.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-23 | A served pair | Point, P10 and P90 present with P10 ≤ point ≤ P90 | `pytest services/forecast/tests/test_phase3_persist.py` |
| REQ-23 | A pair with quantiles missing | Pair not served as complete | Negative case in the same suite |
| REQ-24 | A district aggregate and its entity children | Parent matches the children within the stated tolerance | Reconciliation query |
| REQ-24 | A parent deliberately skewed | Report names the parent, both values and the difference | Negative case against a scratch copy |

Verify: run the persistence check and confirm every served pair carries an ordered P10/point/P90, then run the reconciliation query and confirm no parent differs from its children beyond the stated tolerance.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/epic-horizon-engine.md, section Requirements (REQ-23, REQ-24)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase C
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, forecast response shape
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, quantile heads
