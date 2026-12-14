---
tracker_id: ""
id: 2
type: story
title: "Floors derived from the benchmark, unsupported marking, and one stated policy"
parent: "epic-horizon-policy"
covers: ["REQ-29", "REQ-30", "REQ-31"]
okrs: ["OKR-1"]
invariants: ["INV-4"]
context: ["_bmad-output/initiative-fpi-multihorizon/horizon-policy.md", "services/forecast/app/forecasting/selection.py", "AGENTS.md"]
after: [1]
assignee: ""
refined: true
hitl: true
risk: medium
---

# Floors derived from the benchmark, unsupported marking, and one stated policy

## Description

A published accuracy floor per horizon and crop class is derived from the walk-forward benchmark and applied to every served forecast; a forecast that misses its floor is marked unsupported rather than served as supported; and code, configuration and the governing documents state the same cap and floors. A person approves the policy change before the documents are edited, because it replaces the flat 12 % gate and the 30-day cap.

## Requirements

- **REQ-29 — Floor per horizon and crop class:** WHEN the platform serves a forecast, the platform shall apply the published accuracy floor for that horizon and crop class.
- **REQ-29 — Floors from the benchmark:** WHEN floors are published, each floor shall be derived from the walk-forward benchmark rather than asserted.
- **REQ-29 — Publish the floors:** WHEN floors change, the platform shall publish the new values with the benchmark run they came from.
- **REQ-30 — Mark unsupported:** IF a served forecast misses its accuracy floor, THEN the platform shall mark that pair unsupported.
- **REQ-30 — Do not serve as supported:** IF a pair is marked unsupported, THEN the platform shall not report it as supported in the same response.
- **REQ-31 — One statement of policy:** WHEN the cap or a floor changes, the governing project documents and the service configuration shall state the same value.
- **REQ-31 — Replace the flat gate:** WHEN the policy is stated, the documents shall no longer carry the flat 12 % gate or the 30-day cap as current policy.
- **REQ-31 (OKR-1) — Floor check is measured:** WHEN the serving gate runs, the platform shall record each served horizon's error against its floor.

## Invariants & Boundaries

- Binding invariants: `INV-4` (an unsupported marking never alters settlement, commission, margin or payment logic)
- Must not change: a floor is never lowered to make a served horizon pass — a missed floor marks the pair unsupported and stays recorded.
- Must not change: AGENTS.md and the prd are edited in the same change as the configuration; a document that still states 30 days is a defect this story closes.
- Standing write policy: the document and configuration edit needs the user's approval of the policy values before it is applied.
- Open question carried: OQ-1 (Good and Excellent bands) is decided here; until then the Passable bands of ≤ 10 / 12 / 15 / 18 % at 7 / 30 / 90 / 180 days stand as the floors.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-29 | The published floor table | Each floor matches the benchmark table it cites | Floor-to-benchmark comparison query |
| REQ-30 | A pair whose error misses its floor | Marked unsupported in the response | `pytest services/forecast/tests/test_accuracy_gates.py` |
| REQ-30 | The same response's support field | Reports unsupported, never supported | Negative case in the same suite |
| REQ-31 | AGENTS.md, the prd, horizon-policy.md and the service config | All state the same cap and the same per-horizon floors | Grep for the cap and floor values across the four files |
| REQ-31 | The same four files | No current-policy statement of a 30-day cap or a flat 12 % gate | Grep for the retired values |

Verify: grep the cap and floor values across AGENTS.md, the prd, horizon-policy.md and the service configuration and confirm they agree; then run the floor check and confirm a pair missing its floor is marked unsupported rather than served as supported.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-policy/epic-horizon-policy.md, section Requirements (REQ-29–REQ-31)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase D, §8 D6
- policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, floors and crop classes
- project rules — AGENTS.md, the 30-day cap statements this story replaces
