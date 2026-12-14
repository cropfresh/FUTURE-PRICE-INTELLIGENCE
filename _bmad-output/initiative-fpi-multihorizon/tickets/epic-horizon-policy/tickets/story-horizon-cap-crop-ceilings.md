---
tracker_id: ""
id: 1
type: story
title: "A 180-day cap and crop-class ceilings that refuse with a reason"
parent: "epic-horizon-policy"
covers: ["REQ-27", "REQ-28"]
okrs: []
invariants: ["INV-4"]
context: ["_bmad-output/initiative-fpi-multihorizon/horizon-policy.md", "services/forecast/app/config.py"]
after: []
assignee: ""
refined: true
hitl: false
risk: medium
---

# A 180-day cap and crop-class ceilings that refuse with a reason

## Description

The platform caps advisory forecasts at 180 days and refuses any longer request, and refuses horizons beyond 30 days for a commodity whose historical error exceeds its perishable ceiling. Every refusal names its reason rather than returning an empty forecast.

## Requirements

- **REQ-27 — Cap at 180:** WHEN a forecast is requested at 180 days or less, the platform shall serve it within the cap.
- **REQ-27 — Reject beyond:** IF a request asks for more than 180 days, THEN the platform shall reject it and name the 180-day cap as the reason.
- **REQ-27 — No silent clamp:** IF a request asks for more than 180 days, THEN the platform shall not silently serve the nearest supported horizon in its place.
- **REQ-28 — Perishable ceiling:** WHEN a commodity's historical error exceeds its perishable ceiling, the platform shall refuse horizons longer than 30 days for that commodity.
- **REQ-28 — Name the ceiling:** WHEN the platform refuses on the perishable ceiling, the refusal shall name the commodity's ceiling and the error that exceeded it.
- **REQ-28 — Storable commodities unaffected:** WHEN a commodity's error is within its ceiling, the platform shall not apply the 30-day refusal to it.

## Invariants & Boundaries

- Binding invariants: `INV-4` (a refusal or a served forecast never alters settlement, commission, margin or payment logic)
- Must not change: a refusal returns no forecast value — an empty or zero price would be read as a prediction.
- Must not change: the cap is 180 days, not the previously documented 30 days; the documents that still say 30 are corrected in story 2 (REQ-31).
- Open question carried: OQ-2 sets the perishable ceiling; this story uses the PRD's assumption of 25 % walk-forward MAPE and names it in the refusal text.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-27 | A request for 180 days | Served | `pytest services/forecast/tests/test_market_api.py -k horizon` |
| REQ-27 | A request for 181 days | Rejected naming the 180-day cap; no forecast value returned | Negative case in the same suite |
| REQ-28 | A perishable commodity whose error exceeds its ceiling, at 60 days | Refused naming the ceiling and the measured error | Negative case in the same suite |
| REQ-28 | A storable commodity with error within its ceiling, at 60 days | Served | Same suite |

Verify: request 180 and 181 days for a storable commodity and confirm the first is served and the second refused with the cap named, then request 60 days for a perishable above its ceiling and confirm the refusal names the ceiling and the measured error.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-policy/epic-horizon-policy.md, section Requirements (REQ-27, REQ-28)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase D
- policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, cap and crop ceilings
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, structured error shape
