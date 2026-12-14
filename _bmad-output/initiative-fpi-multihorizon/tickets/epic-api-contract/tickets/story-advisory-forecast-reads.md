---
tracker_id: ""
id: 1
type: story
title: "The forecast endpoint states support, band, champion, as-of and disclaimer, and the listing reads expose horizon support"
parent: "epic-api-contract"
covers: ["REQ-32", "REQ-33", "REQ-37", "REQ-38"]
okrs: []
invariants: ["INV-4", "INV-5", "INV-6"]
context: ["services/forecast/app/main.py", "services/forecast/app/market.py", "_bmad-output/initiative-fpi-multihorizon/api-contract.md"]
after: []
assignee: ""
refined: true
hitl: false
risk: medium
---

# The forecast endpoint states support, band, champion, as-of and disclaimer, and the listing reads expose horizon support

## Description

The forecast endpoint accepts only the seven supported horizons and rejects any other value with a structured error; every response states support status, point forecast, P10–P90 interval, champion model, data-as-of, exogenous coverage and the advisory disclaimer. The commodity listing and the context read expose storability, maximum supported horizon and drill-down context.

## Requirements

- **REQ-32 — Seven horizons only:** WHEN the forecast endpoint receives a horizon, the endpoint shall accept it only if it is one of the seven supported horizons.
- **REQ-32 — Structured rejection:** IF the horizon is not one of the seven, THEN the endpoint shall reject it with a structured error naming the supported set.
- **REQ-33 — State support status:** WHEN the endpoint answers, the response shall state the pair's support status.
- **REQ-33 — State point and interval:** WHEN the endpoint answers, the response shall state the point forecast and the P10–P90 interval.
- **REQ-33 — State champion and as-of:** WHEN the endpoint answers, the response shall state the champion model and the data-as-of date.
- **REQ-33 — State coverage and disclaimer:** WHEN the endpoint answers, the response shall state exogenous coverage and the advisory disclaimer.
- **REQ-33 (INV-5) — Stale carries its date:** IF the forecast rests on data older than the current run, THEN the response shall carry the stale flag with its as-of date.
- **REQ-37 — Listing states storability and ceiling:** WHEN the commodity listing answers, each commodity shall carry its storability class and maximum supported horizon.
- **REQ-38 — Context drill-down:** WHEN the context read receives a commodity, state, district or mandi, the read shall return that level's seasonal and weather context.

## Invariants & Boundaries

- Binding invariants: `INV-4` (advisory only), `INV-5` (as-of honesty), `INV-6` (a response carrying a forecast or interval carries the disclaimer)
- Must not change: the refusal reason and the unsupported marking are decided by epic-horizon-policy; this story renders them and never re-derives them.
- Must not change: the response carries no field that reads as a price guarantee, and no settlement, commission or margin value.
- Payload cap: the forecast payload stays JSON inside the 30-day horizon cap of the platform rule; a longer horizon is served only through the documented horizon field.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-32 | A request for each of the seven horizons | All seven accepted | `pytest services/forecast/tests/test_market_api.py` |
| REQ-32 | A request for 45 days | Structured error naming the supported set | Negative case in the same suite |
| REQ-33 | Any served forecast | All seven fields present, disclaimer included | Same suite, response-shape assertion |
| REQ-33 (INV-5) | A forecast on data past its freshness budget | Stale flag and as-of date present | Negative case in the same suite |
| REQ-37 | The commodity listing | Storability class and maximum supported horizon per commodity | Same suite |
| REQ-38 | A district-level context request | Seasonal and weather context for that district | Same suite |

Verify: call the forecast endpoint for all seven horizons and confirm each response carries every stated field including the disclaimer, then request 45 days and confirm the structured error names the supported set.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-api-contract/epic-api-contract.md, section Requirements (REQ-32, REQ-33, REQ-37, REQ-38)
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, forecast response shape
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase E
- policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, support and refusal
