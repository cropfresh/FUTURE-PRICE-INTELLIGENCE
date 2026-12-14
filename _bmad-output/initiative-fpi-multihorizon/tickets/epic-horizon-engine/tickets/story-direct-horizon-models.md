---
tracker_id: ""
id: 1
type: story
title: "Seven direct per-horizon models, each benchmarked against naive baselines on the same folds"
parent: "epic-horizon-engine"
covers: ["REQ-20", "REQ-21", "REQ-22"]
okrs: ["OKR-1"]
invariants: ["INV-2", "INV-9"]
context: ["services/forecast/app/forecasting/engine.py", "services/forecast/app/forecasting/series.py"]
after: []
assignee: ""
refined: true
hitl: false
risk: high
---

# Seven direct per-horizon models, each benchmarked against naive baselines on the same folds

## Description

Walk-forward folds are built on calendar time, seven horizons are each trained as a direct model on their own target, and every horizon is scored against the naive and seasonal-naive baselines on identical folds. The evaluated entity set per horizon is chosen by the continuity bar, not by lifetime row count.

## Requirements

- **REQ-20 — Folds on calendar time:** WHEN the benchmark builds folds, the benchmark shall split them on calendar time rather than on row count.
- **REQ-20 — No fold crosses the origin:** WHEN a fold is built, the benchmark shall keep every training observation on or before that fold's origin date.
- **REQ-20 — Evaluated set by the continuity bar:** WHEN the benchmark selects evaluated entities for a horizon, the benchmark shall select series meeting the continuity bar, not lifetime row count.
- **REQ-20 — Fail below the bar:** IF a horizon's evaluated set falls below the continuity bar, THEN the build shall fail and name the horizon rather than report a percentage.
- **REQ-21 — Exactly seven horizons:** WHEN the engine serves forecasts, the engine shall serve the horizons of 7, 14, 30, 60, 90, 120 and 180 days.
- **REQ-21 — No other horizon:** IF a horizon outside those seven is requested of the engine, THEN the engine shall refuse it and name the supported set.
- **REQ-22 — Direct model per horizon:** WHEN the engine trains a horizon, the engine shall train a direct model whose target is that horizon's own lead.
- **REQ-22 — No recursive chain:** WHEN the engine produces a horizon's forecast, the engine shall not derive it by chaining shorter-horizon predictions.
- **REQ-22 (OKR-1) — Score every horizon:** WHEN the benchmark completes, the benchmark shall report per-horizon MAPE for every served horizon and for both naive baselines on the same folds.

## Invariants & Boundaries

- Binding invariants: `INV-2` (every feature used is dated on or before the origin), `INV-9` (the benchmark's memory and planner settings apply to that step only)
- Must not change: the baseline definitions — a benchmark that redefines naive is not comparable with the recorded backtest medians.
- Must not change: `INV-4` — nothing trained or served here touches settlement, commission, margin or payment logic.
- Open question carried: the continuity bar's exact denominator is REQ-09's top-200 series; a horizon evaluated on fewer series than the bar requires fails by design.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-20 | A benchmark run | Folds split on calendar dates, each training window ending on its origin date | `pytest services/forecast/tests/test_phase3_backtest.py` |
| REQ-20 | A series with recent months empty but a long lifetime | Excluded from the evaluated set and named | Continuity-bar selection query |
| REQ-21 | A request for a 45-day horizon at the engine | Refused, supported set named | Negative case in `test_phase3_models.py` |
| REQ-22 | A horizon's trained model | Its target is that horizon's lead, not a chained shorter prediction | `pytest services/forecast/tests/test_phase3_models.py` |
| REQ-22 (OKR-1) | A completed benchmark | Per-horizon MAPE for all seven horizons and both baselines on identical folds | Benchmark report |

Verify: run the benchmark and confirm it prints per-horizon MAPE for all seven horizons and both naive baselines on identical folds, and that the evaluated-set report names every excluded series with its reason.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/epic-horizon-engine.md, section Requirements (REQ-20–REQ-22)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase C
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, six families and benchmark protocol
- policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, the seven horizons
