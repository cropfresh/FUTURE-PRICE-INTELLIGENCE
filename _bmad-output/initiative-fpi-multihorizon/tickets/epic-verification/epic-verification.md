---
tracker_id: ""
type: epic
title: "Verification and closeout"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-6", "REQ-41", "REQ-42", "REQ-43"]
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
refined: true
risk: medium
---

# Verification and closeout

## Description

Phase F of the brief (prd §4): prove the rede didn't just run — leakage, API-contract, unit and walk-forward checks pass for every phase, the closeout report states counts, benchmark and endpoint status, and nothing is left behind. Reads the reconciled counts from epic-data-truth, the benchmark from epic-horizon-engine and the endpoint contract from epic-api-contract.

## Outcome

The initiative closes on evidence: a report a reviewer can re-run, whose every claim traces to a check that passes, with no debris in the datasets or the process table.

## Requirements

<!-- CAP-6 clauses copied verbatim from the parent initiative's Requirements section; the OKR tag names the OKR each clause moves. -->

- **REQ-41** (CAP-6): The test suite shall cover leakage, API contract, unit, and walk-forward backtest behaviour for every phase.
- **REQ-42** (CAP-6): The closeout report shall state dataset counts, a model-by-horizon benchmark table, verified endpoints, and remaining operational items. (OKR-1, OKR-5)
- **REQ-43** (CAP-6): The datasets and session shall carry no test-debris rows and no orphaned background processes after verification.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table; Owning Stories filled at slicing. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Closeout report reproduces the benchmark table from stored data | 1 |
| OKR-5 Endpoint health (CAP-5) | HTTP status and latency per documented endpoint | API not running at measurement; `/admin/health` docstring records tens of seconds | All endpoints 200 inside their budgets | Same, with `/admin/health` under 2 s | Not stated — OQ-1 | Contract checks exercise every documented endpoint; status recorded in the closeout report | 1 |

## Invariants

- **INV-7 — Secrets:** The platform shall read credentials from environment configuration and never print or commit them.
- **INV-8 — Debris:** IF a test or analysis creates rows or processes, THEN it shall remove them before the session ends.

## Stories

| # | id | Story | Covers | After |
| --- | --- | --- | --- | --- |
| 1 | 1 | [Verification run and closeout report](tickets/story-verification-closeout.md) | REQ-41, REQ-42, REQ-43 | — |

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

- **Decision (2026-12-14, slicing):** one story, not three. REQ-41, REQ-42 and REQ-43 are a single journey — run the checks, write the report from that run, sweep the debris — and splitting them would produce stories that cannot be verified apart: a report with no run behind it, or a debris sweep with nothing to sweep.
- **Assumption:** the closeout run is a fresh full-suite run, not a restatement of the 2026-12-14 baseline (232 passed / 3 failed). The three pre-existing failures are named in the report rather than fixed here.
- **hitl:** the closeout needs a person to confirm the report is accepted as the initiative's closure; the run itself is automated.
- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
