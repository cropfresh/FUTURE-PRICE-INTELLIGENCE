---
tracker_id: ""
id: 3
type: story
title: "Dashboard horizon chips carry bands and per-horizon accuracy, and refuse with a reason"
parent: "epic-api-contract"
covers: ["REQ-39", "REQ-40"]
okrs: []
invariants: ["INV-4", "INV-5", "INV-6"]
context: ["services/dashboard/app/forecast/page.jsx", "services/dashboard/app/crop-view/page.jsx", "_bmad-output/initiative-fpi-multihorizon/api-contract.md"]
after: [1]
assignee: ""
refined: true
hitl: false
risk: medium
---

# Dashboard horizon chips carry bands and per-horizon accuracy, and refuse with a reason

## Description

The dashboard offers 7-day, 30-day, 3-month and 6-month horizon selection with P10–P90 bands and per-horizon accuracy beside each chip, and an unsupported horizon states its reason and shows no forecast. Renders the forecast read from story 1 on a low-end phone and low bandwidth.

## Requirements

- **REQ-39 — Four horizon chips:** WHEN the dashboard renders a commodity view, the dashboard shall offer 7-day, 30-day, 3-month and 6-month horizon selection.
- **REQ-39 — Bands on the chip:** WHEN a horizon is selected, the dashboard shall show that horizon's P10–P90 band.
- **REQ-39 — Accuracy beside the chip:** WHEN a horizon chip renders, the dashboard shall show that horizon's accuracy beside it.
- **REQ-40 — State the reason:** IF a horizon is unsupported for the commodity, THEN the dashboard shall state the reason.
- **REQ-40 — Show no forecast:** IF a horizon is unsupported for the commodity, THEN the dashboard shall show no forecast value for it.
- **REQ-40 — No placeholder price:** IF a horizon is unsupported, THEN the dashboard shall not render a zero, dash or previous horizon's value in place of a forecast.

## Invariants & Boundaries

- Binding invariants: `INV-4` (advisory only), `INV-5` (a chip resting on older data shows its as-of date and stale flag), `INV-6` (a shown band carries the advisory disclaimer)
- Must not change: the dashboard never computes a forecast or a band; it renders what the API returned.
- Must not change: the four chips are the only horizon selection offered — a fifth chip is a policy change, not a dashboard change.
- Platform rule: the view renders on low-end phones and low bandwidth, so a chip carries no more than the band and the accuracy it needs.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-39 | A commodity view at phone width | Four chips, each with its band and its accuracy | `pytest services/forecast/tests/test_dashboard_contract.py` |
| REQ-39 | Selecting the 6-month chip | That horizon's band shown | `pytest services/forecast/tests/test_crop_view_dashboard.py` |
| REQ-40 | A commodity whose horizon is unsupported | Reason stated and no forecast value shown | Negative case in the same suite |
| REQ-40 | The same unsupported chip | No zero, dash or previous value in place of a forecast | Same negative case |

Verify: render the commodity view at phone width and confirm four chips each carry a band and an accuracy figure, then open a commodity with an unsupported horizon and confirm the reason is stated with no forecast value shown.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-api-contract/epic-api-contract.md, section Requirements (REQ-39, REQ-40)
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, dashboard contract
- policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, refusal reasons
- project rules — AGENTS.md, low-end phone and low-bandwidth rendering rule
