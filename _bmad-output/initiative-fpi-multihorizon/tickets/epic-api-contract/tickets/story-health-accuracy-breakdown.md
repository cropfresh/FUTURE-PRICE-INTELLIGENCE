---
tracker_id: ""
id: 2
type: story
title: "Liveness, readiness and admin health stay separate and accuracy breaks down by horizon, family and crop class"
parent: "epic-api-contract"
covers: ["REQ-34", "REQ-35", "REQ-36"]
okrs: ["OKR-5"]
invariants: ["INV-4", "INV-7"]
context: ["services/forecast/app/health.py", "services/forecast/app/main.py"]
after: [1]
assignee: ""
refined: true
hitl: false
risk: medium
---

# Liveness, readiness and admin health stay separate and accuracy breaks down by horizon, family and crop class

## Description

The liveness check answers without touching the database and readiness answers in one round trip; the administrative health response reports ingestion, gap, model, exogenous and evaluation status inside its latency budget; and the accuracy summary breaks error, bias and directional accuracy down by horizon, model family and crop class with baseline lift.

## Requirements

- **REQ-34 — Liveness without a database call:** WHEN the liveness check is called, the check shall answer without a database call.
- **REQ-34 — Readiness in one round trip:** WHEN the readiness check is called, the check shall answer in one database round trip.
- **REQ-35 — Report the five blocks:** WHEN the administrative health response is served, it shall report ingestion freshness, gap counts, model freshness, exogenous freshness and evaluation status.
- **REQ-35 — Inside the budget:** WHEN the administrative health response is served, it shall answer inside its latency budget.
- **REQ-36 — Break down by horizon:** WHEN the accuracy summary is served, it shall break error, bias and directional accuracy down by horizon.
- **REQ-36 — Break down by family and crop class:** WHEN the accuracy summary is served, it shall break the same measures down by model family and by crop class.
- **REQ-36 — State the lift:** WHEN a breakdown is served, it shall state each group's lift over its baseline.
- **REQ-35 (OKR-5) — Record status and latency:** WHEN the healthcheck run completes, the platform shall record each documented endpoint's status and latency.

## Invariants & Boundaries

- Binding invariants: `INV-4` (advisory only), `INV-7` (credentials come from environment configuration and are never printed)
- Must not change: `/admin/health` stays public and returns only aggregates — no row-level data and no credential.
- Must not change: a failed block is reported as failed; the response never substitutes a zero or an empty list for an unreachable source.
- Sibling boundary: story 1 owns the forecast read in the same module; this story carries `after: [1]` because both edit `services/forecast/app/main.py`.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-34 | The liveness check with the database unreachable | Answers successfully | `pytest services/forecast/tests/test_admin_auth.py` |
| REQ-34 | The readiness check | Exactly one database round trip | Query-count assertion in the same suite |
| REQ-35 | The administrative health response | All five blocks present | Same suite |
| REQ-35 | The same response's latency | Inside its budget | Latency assertion in the same suite |
| REQ-36 | The accuracy summary | Breakdown by horizon, family and crop class with lift | `pytest services/forecast/tests/test_market_api.py -k accuracy` |
| REQ-35 (OKR-5) | A healthcheck run | Per-endpoint status and latency recorded | Healthcheck run output |

Verify: call the liveness check with the database stopped and confirm it answers, then read the accuracy summary and confirm each of the three breakdowns carries its lift over baseline.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-api-contract/epic-api-contract.md, section Requirements (REQ-34–REQ-36)
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, health and accuracy endpoints
- monitoring — docs/forecast/live_monitoring.md, latency budgets
- project rules — AGENTS.md, `/admin/health` stays public and returns only aggregates
