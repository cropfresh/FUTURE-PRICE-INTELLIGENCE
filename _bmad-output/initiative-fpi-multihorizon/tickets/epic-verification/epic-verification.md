---
tracker_id: ""
type: epic
title: "Verification and closeout"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-6"]
okrs: ["OKR-1", "OKR-5"]
invariants: ["INV-7", "INV-8"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/api-contract.md"
  - "_bmad-output/initiative-fpi-multihorizon/model-portfolio.md"
after:
  - "epic-data-truth"
  - "epic-horizon-engine"
  - "epic-api-contract"
refined: false
risk: medium
---

# Verification and closeout

## Description

Phase F of the brief (prd §4): prove the rede didn't just run — leakage, API-contract, unit and walk-forward checks pass for every phase, the closeout report states counts, benchmark and endpoint status, and nothing is left behind. Reads the reconciled counts from epic-data-truth, the benchmark from epic-horizon-engine and the endpoint contract from epic-api-contract.

## Outcome

The initiative closes on evidence: a report a reviewer can re-run, whose every claim traces to a check that passes, with no debris in the datasets or the process table.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Closeout report reproduces the benchmark table from stored data | — |
| OKR-5 Endpoint health (CAP-5) | HTTP status and latency per documented endpoint | API not running at measurement; `/admin/health` docstring records tens of seconds | All endpoints 200 inside their budgets | Same, with `/admin/health` under 2 s | Not stated — OQ-1 | Contract checks exercise every documented endpoint; status recorded in the closeout report | — |

## Invariants

- **INV-7 — Secrets:** The platform shall read credentials from environment configuration and never print or commit them.
- **INV-8 — Debris:** IF a test or analysis creates rows or processes, THEN it shall remove them before the session ends.

## Done when

- Leakage, API-contract, unit and walk-forward checks pass for every phase in one recorded run.
- The closeout report states dataset counts, the model-by-horizon benchmark and the status of each documented endpoint.
- No `ZZTest*` or `ZZFeatureDistrict*` rows and no orphaned background processes remain (INV-8).
- No secret is printed or committed anywhere in the run's outputs (INV-7).

## Boundaries

- Non-goal: no new capability ships here — this epic verifies and closes the other five.
- Touch point: full test suite — baseline 232 passed / 3 failed on 2026-12-14 (prd §5); owner: epic-verification for the closeout run.
- Sibling boundary: the artifacts it verifies are owned by epics 1–5.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-6)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase F, §5 measured baseline
- api contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, benchmark protocol

## Notes

- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
