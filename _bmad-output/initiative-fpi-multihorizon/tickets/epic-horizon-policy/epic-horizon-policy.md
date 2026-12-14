---
tracker_id: ""
type: epic
title: "Horizon policy and calibrated gates"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-4"]
okrs: ["OKR-1"]
invariants: ["INV-4"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/horizon-policy.md"
after: ["epic-horizon-engine"]
refined: false
risk: medium
---

# Horizon policy and calibrated gates

## Description

Phase D of the brief (prd §4): turn the engine's walk-forward evidence into policy — a 180-day maximum, crop-class ceilings, and per-horizon accuracy floors that replace the flat 12 % gate and the 30-day cap, changed together in code, configuration and the governing documents. Decides, per horizon and crop class, what is offered, what is marked unsupported, and what is refused.

## Outcome

A perishable beyond its safe horizon is refused with its reason instead of silently forecast, and every horizon that is offered carries a floor it has actually met.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Floor check inside the serving gate, per horizon and crop class, per run | — |

## Invariants

- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.

## Done when

- The 180-day cap and per-crop-class ceilings are stated identically in code, configuration and the governing documents (AGENTS.md, prd, horizon-policy.md changed together).
- A perishable request beyond its safe horizon is refused with a stated reason.
- A forecast that misses its horizon's floor is marked unsupported rather than served as healthy.
- Floors are derived from the walk-forward benchmark, not asserted.

## Boundaries

- Non-goal: no endpoint shape or dashboard change here — Phase E consumes the policy's decisions.
- Touch point: AGENTS.md and the prd — 30-day cap statements edited in the same change (REQ-31); owner: epic-horizon-policy.
- Sibling boundary: the benchmark it reads is published by epic-horizon-engine.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-4)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase D, §8 D6
- horizon policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md

## Notes

- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative; this epic is where floor values are decided.
