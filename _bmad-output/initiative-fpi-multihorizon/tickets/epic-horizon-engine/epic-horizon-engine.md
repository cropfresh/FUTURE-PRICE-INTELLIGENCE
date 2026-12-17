---
tracker_id: ""
type: epic
title: "Multi-horizon forecasting engine"
parent: "initiative-fpi-multihorizon"
status: done
covers: ["CAP-3", "REQ-20", "REQ-21", "REQ-22", "REQ-23", "REQ-24", "REQ-25", "REQ-26"]
okrs: ["OKR-1", "OKR-6"]
invariants: ["INV-2", "INV-4", "INV-9"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/model-portfolio.md"
after:
  - "epic-data-truth"
  - "epic-entity-signals"
refined: true
risk: high
---

# Multi-horizon forecasting engine

## Description

Phase C of the brief (prd §4): replace the single 30-day model with direct per-horizon models across the six-family portfolio, each horizon trained on its own target, selected per entity and horizon by out-of-time walk-forward evidence, with quantile intervals and a reconciled parent-level forecast. Reads the leakage-safe store from epic-entity-signals against the honest evaluation record from epic-data-truth.

## Outcome

A farmer or analyst at any of the seven horizons gets a point forecast from a model actually trained for that horizon, with a band, a named champion, and accuracy measured the same way it will be judged.

## Requirements

<!-- CAP-3 clauses copied verbatim from the parent initiative's Requirements section; the OKR tag names the OKR each clause moves. -->

- **REQ-20** (CAP-3): The platform shall build walk-forward folds on calendar time for every evaluated entity. (OKR-1)
- **REQ-21** (CAP-3): The platform shall serve seven horizons of 7, 14, 30, 60, 90, 120, and 180 days.
- **REQ-22** (CAP-3): The platform shall train each horizon as a direct model with its own target.
- **REQ-23** (CAP-3): The platform shall emit point, P10, and P90 forecasts for every served horizon.
- **REQ-24** (CAP-3): The platform shall reconcile entity forecasts to their district and commodity aggregates.
- **REQ-25** (CAP-3): The champion for each entity and horizon shall be the lowest-error candidate on out-of-time walk-forward validation. (OKR-6)
- **REQ-26** (CAP-3): IF no candidate beats the naive baseline, THEN the platform shall serve the baseline and record that choice. (OKR-6)

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table; Owning Stories filled at slicing. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Walk-forward benchmark harness, per horizon and family, per run | 1 |
| OKR-6 Champion coverage (CAP-3) | Served (entity, horizon) pairs with a recorded out-of-time champion | 1,054 entity pairs and 8,553 horizon pairs recorded; LightGBM champions 119 of 1,054; no GBDT champion at any horizon bucket | 100 % of served pairs carry a champion from out-of-time validation | Every served pair's champion is at or below its naive baseline, or the baseline is served | Not stated — OQ-1 | Champion registry joined to served pairs after each selection run | 3 |

## Invariants

- **INV-2 — Leakage:** The platform shall exclude every feature, weather, seasonal, and exogenous value dated after the forecast origin date.
- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- **INV-9 — Analytical scope:** IF a step is scoped for heavy analysis, THEN its memory and planner settings shall apply to that step only.

## Stories

| # | id | Story | Covers | After |
| --- | --- | --- | --- | --- |
| 1 | 1 | [Seven direct per-horizon models against naive baselines](tickets/story-direct-horizon-models.md) | REQ-20, REQ-21, REQ-22 | — |
| 2 | 2 | [Quantile bands and reconciled parents](tickets/story-quantile-bands-reconciliation.md) | REQ-23, REQ-24 | 1 |
| 3 | 3 | [Out-of-time champion or the baseline](tickets/story-out-of-time-champion.md) | REQ-25, REQ-26 | 1, 2 |

## Done when

- Each of the seven horizons is served by a model trained directly on that horizon's target.
- Every served (entity, horizon) pair carries a recorded champion chosen on out-of-time walk-forward splits against both naive baselines (OKR-6 Passable).
- Every served pair carries P10, P50 and P90 quantiles and a reconciled parent-level forecast.
- A pair whose best candidate does not beat its naive baseline is served the baseline instead.

## Boundaries

- Non-goal: no API surface or dashboard change here — Phase E consumes the engine's outputs.
- Touch point: `forecast_evaluations` — scored by the Phase A record this epic is judged against; owner: epic-data-truth.
- Sibling boundary: per-horizon floors and the 180-day cap are set by epic-horizon-policy after this epic's benchmark exists.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-3)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase C, §8 D1–D2
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, six families and benchmark protocol

## Notes

- **Decision (2026-12-14, slicing) — the analyst's Phase C finding, answered:** the finding was that a seven-horizon build reaches only 26 % of the store and its lifetime row-count gate cannot see the continuity defect. The answer is that the gate is not a lifetime row count. Story 1 selects each horizon's evaluated entities by the continuity bar from epic-data-truth REQ-09 (a series must cover 24 of the last 26 months, or be covered by a verified upstream gap), so a series whose recent months are empty is excluded by name rather than hidden inside a favourable lifetime average. A build that serves a horizon whose evaluated set falls below the bar fails rather than reporting a percentage. This changes no parent requirement; it fixes how REQ-20's "every evaluated entity" is chosen.
- **Decision (2026-12-14, slicing):** three stories by verifiable outcome — models and benchmark, bands and reconciliation, then selection. Story 3 carries `after: [1, 2]` because the champion record is written alongside the band output for the same served pair.
- **Assumption:** the six-family portfolio in model-portfolio.md is the candidate set; adding or dropping a family is a portfolio decision, not a story change.
- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
- Waits on epic-horizon-policy for floor values: the engine publishes the benchmark; the policy turns it into gates (prd §4 Phase D).
