---
tracker_id: ""
type: epic
title: "Multi-horizon forecasting engine"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-3"]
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
refined: false
risk: high
---

# Multi-horizon forecasting engine

## Description

Phase C of the brief (prd §4): replace the single 30-day model with direct per-horizon models across the six-family portfolio, each horizon trained on its own target, selected per entity and horizon by out-of-time walk-forward evidence, with quantile intervals and a reconciled parent-level forecast. Reads the leakage-safe store from epic-entity-signals against the honest evaluation record from epic-data-truth.

## Outcome

A farmer or analyst at any of the seven horizons gets a point forecast from a model actually trained for that horizon, with a band, a named champion, and accuracy measured the same way it will be judged.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Walk-forward benchmark harness, per horizon and family, per run | — |
| OKR-6 Champion coverage (CAP-3) | Served (entity, horizon) pairs with a recorded out-of-time champion | 1,054 entity pairs and 8,553 horizon pairs recorded; LightGBM champions 119 of 1,054; no GBDT champion at any horizon bucket | 100 % of served pairs carry a champion from out-of-time validation | Every served pair's champion is at or below its naive baseline, or the baseline is served | Not stated — OQ-1 | Champion registry joined to served pairs after each selection run | — |

## Invariants

- **INV-2 — Leakage:** The platform shall exclude every feature, weather, seasonal, and exogenous value dated after the forecast origin date.
- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- **INV-9 — Analytical scope:** IF a step is scoped for heavy analysis, THEN its memory and planner settings shall apply to that step only.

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

- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
- Waits on epic-horizon-policy for floor values: the engine publishes the benchmark; the policy turns it into gates (prd §4 Phase D).
