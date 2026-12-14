---
tracker_id: ""
type: epic
title: "API and dashboard contract"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-5", "REQ-32", "REQ-33", "REQ-34", "REQ-35", "REQ-36", "REQ-37", "REQ-38", "REQ-39", "REQ-40"]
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
refined: true
risk: medium
---

# API and dashboard contract

## Description

Phase E of the brief (prd §4): serve the seven horizons through the documented endpoints — forecast with support status, band, champion and as-of date; accuracy broken down by horizon, model family and crop class; health split into liveness, readiness and administrative jobs — and give the dashboard 7-day through 6-month horizon selection. Consumes the engine's quantiles and the policy's support and refusal decisions.

## Outcome

A farmer on a low-end phone and an analyst over the API both get the same honest answer: what is forecast, how sure, since when, and how good that horizon has actually been.

## Requirements

<!-- CAP-5 clauses copied verbatim from the parent initiative's Requirements section; the OKR tag names the OKR each clause moves. -->

- **REQ-32** (CAP-5): The forecast endpoint shall accept only the seven supported horizons and reject any other value with a structured error.
- **REQ-33** (CAP-5): Each forecast response shall state support status, point forecast, P10–P90 interval, champion model, data-as-of, exogenous coverage, and disclaimer.
- **REQ-34** (CAP-5): The liveness check shall answer without a database call, and readiness with one round trip. (OKR-5)
- **REQ-35** (CAP-5): The administrative health response shall report ingestion freshness, gap counts, model freshness, exogenous freshness, and evaluation status within its latency budget. (OKR-5)
- **REQ-36** (CAP-5): The accuracy summary shall break error, bias, and directional accuracy down by horizon, model family, and crop class, with baseline lift.
- **REQ-37** (CAP-5): The commodity listing shall report each commodity's storability class and maximum supported horizon.
- **REQ-38** (CAP-5): The platform shall expose seasonal and weather context for commodity, state, district, and mandi drill-downs.
- **REQ-39** (CAP-5): The dashboard shall offer 7-day, 30-day, 3-month, and 6-month horizon selection with P10–P90 bands and per-horizon accuracy.
- **REQ-40** (CAP-5): IF a horizon is unsupported for a commodity, THEN the dashboard shall state the reason and show no forecast.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table; Owning Stories filled at slicing. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-5 Endpoint health (CAP-5) | HTTP status and latency per documented endpoint | API not running at measurement; `/admin/health` docstring records tens of seconds | All endpoints 200 inside their budgets | Same, with `/admin/health` under 2 s | Not stated — OQ-1 | Latency and status per endpoint from the daily healthcheck run | 2 |

## Invariants

- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- **INV-5 — As-of honesty:** IF a forecast rests on data older than the current run, THEN the response shall carry its as-of date and stale flag.
- **INV-6 — Disclaimer:** IF a response carries a forecast or interval, THEN it shall carry the advisory disclaimer.
- **INV-7 — Secrets:** The platform shall read credentials from environment configuration and never print or commit them.

## Stories

| # | id | Story | Covers | After |
| --- | --- | --- | --- | --- |
| 1 | 1 | [Advisory forecast and context reads](tickets/story-advisory-forecast-reads.md) | REQ-32, REQ-33, REQ-37, REQ-38 | — |
| 2 | 2 | [Health split and accuracy breakdown](tickets/story-health-accuracy-breakdown.md) | REQ-34, REQ-35, REQ-36 | 1 |
| 3 | 3 | [Dashboard horizon chips and refusal](tickets/story-dashboard-horizon-chips.md) | REQ-39, REQ-40 | 1 |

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

- **Decision (2026-12-14, slicing):** three stories — the advisory read surface, the operational reads, then the dashboard. REQ-37 and REQ-38 ride with the forecast read because a commodity listing and its drill-down context are the same journey as asking for that commodity's forecast; splitting them would give two stories sharing one response builder.
- **Decision (2026-12-14, slicing):** story 2 carries `after: [1]` on a real collision, not on order — both add endpoints to `services/forecast/app/main.py`, so they cannot be built in parallel. Story 3 carries `after: [1]` because the chips render the forecast read.
- **Assumption:** dashboard work stays in the existing Next.js 15 app; no new frontend stack.
- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
