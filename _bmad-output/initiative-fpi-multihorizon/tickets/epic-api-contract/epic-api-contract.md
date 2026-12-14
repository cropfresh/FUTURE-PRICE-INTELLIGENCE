---
tracker_id: ""
type: epic
title: "API and dashboard contract"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-5"]
okrs: ["OKR-5"]
invariants: ["INV-4", "INV-5", "INV-6", "INV-7"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/api-contract.md"
  - "_bmad-output/initiative-fpi-multihorizon/horizon-policy.md"
after:
  - "epic-horizon-engine"
  - "epic-horizon-policy"
refined: false
risk: medium
---

# API and dashboard contract

## Description

Phase E of the brief (prd §4): serve the seven horizons through the documented endpoints — forecast with support status, band, champion and as-of date; accuracy broken down by horizon, model family and crop class; health split into liveness, readiness and administrative jobs — and give the dashboard 7-day through 6-month horizon selection. Consumes the engine's quantiles and the policy's support and refusal decisions.

## Outcome

A farmer on a low-end phone and an analyst over the API both get the same honest answer: what is forecast, how sure, since when, and how good that horizon has actually been.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-5 Endpoint health (CAP-5) | HTTP status and latency per documented endpoint | API not running at measurement; `/admin/health` docstring records tens of seconds | All endpoints 200 inside their budgets | Same, with `/admin/health` under 2 s | Not stated — OQ-1 | Latency and status per endpoint from the daily healthcheck run | — |

## Invariants

- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- **INV-5 — As-of honesty:** IF a forecast rests on data older than the current run, THEN the response shall carry its as-of date and stale flag.
- **INV-6 — Disclaimer:** IF a response carries a forecast or interval, THEN it shall carry the advisory disclaimer.
- **INV-7 — Secrets:** The platform shall read credentials from environment configuration and never print or commit them.

## Done when

- The forecast endpoint accepts all seven horizons and answers with support status, P50 point, P10–P90 band, champion model, data as-of date, exogenous coverage and the advisory disclaimer.
- Accuracy is broken down by horizon, model family and crop class through the documented endpoint.
- Liveness, readiness and administrative-job health are separate endpoints (OKR-5 Passable).
- The dashboard offers 7-day, 30-day, 3-month and 6-month horizon chips with bands and per-horizon accuracy.

## Boundaries

- Non-goal: no model or policy change here — this epic serves what Phases C–D produce.
- Touch point: farmer-facing views — must render on low-end phones and low bandwidth (platform rule); owner: epic-api-contract.
- Sibling boundary: refusal reasons and unsupported markings are decided by epic-horizon-policy; this epic only renders them.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-5)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase E
- api contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md
- horizon policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, support and refusal

## Notes

- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
- Assumption: dashboard work stays in the existing Next.js 15 app; no new frontend stack.
