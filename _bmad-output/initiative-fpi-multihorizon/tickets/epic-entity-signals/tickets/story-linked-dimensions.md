---
tracker_id: ""
id: 1
type: story
title: "Commodities and mandis become links carrying storability and a maximum eligible horizon"
parent: "epic-entity-signals"
covers: ["REQ-12", "REQ-13"]
okrs: ["OKR-1"]
invariants: ["INV-2"]
context: ["db/migrations/024_entity_exogenous.up.sql", "services/forecast/app/phase2/hygiene.py"]
after: []
assignee: ""
refined: true
hitl: true
risk: high
---

# Commodities and mandis become links carrying storability and a maximum eligible horizon

## Description

Every commodity links to its group, variety, grade, storability class and maximum eligible horizon; every mandi links to its district, state and coordinates where known, with the ones lacking coordinates flagged. This is the dimension layer every later feature and every horizon refusal reads.

## Requirements

- **REQ-12 — Link the commodity:** WHEN the platform loads the commodity dimension, the platform shall link each commodity to its group, variety and grade.
- **REQ-12 — Storability class:** WHEN the platform loads the commodity dimension, the platform shall assign each commodity one storability class.
- **REQ-12 — Maximum eligible horizon:** WHEN the platform assigns a storability class, the platform shall record the maximum eligible horizon that class allows.
- **REQ-12 — No commodity without a ceiling:** IF a commodity has no storability class, THEN the platform shall refuse to serve a horizon for it and report the commodity.
- **REQ-13 — Link the mandi:** WHEN the platform loads the mandi dimension, the platform shall link each mandi to its district and state.
- **REQ-13 — Coordinates where known:** WHEN coordinates are known for a mandi, the platform shall record them on that mandi.
- **REQ-13 — Flag the gap:** IF a mandi has no coordinates, THEN the platform shall flag it rather than drop it or guess a location.

## Invariants & Boundaries

- Binding invariants: `INV-2` (leakage — the storability class and ceiling are properties of the commodity, not of any observation dated after the origin)
- Must not change: the horizon ceiling recorded here is data; the refusal that enforces it belongs to epic-horizon-policy (REQ-28).
- Must not change: no mandi is dropped for missing coordinates — the flag is the record, and a dropped mandi silently shrinks the forecastable set.
- Standing write policy: the dimension load runs as a dry run until the user approves the write in writing.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-12 | The full commodity dimension | Every commodity has group, variety, grade, storability class and maximum eligible horizon | Commodity dimension completeness query |
| REQ-12 | A commodity with no storability class | Horizon refused and the commodity reported | Negative case in `pytest services/forecast/tests/test_features.py` |
| REQ-13 | The full mandi dimension | Every mandi has district and state | Mandi dimension completeness query |
| REQ-13 | A mandi with no coordinates | Mandi present and flagged, not dropped | Flagged-mandi list query |

Verify: run the two completeness queries against the live database and confirm zero commodities without a storability class and zero mandis without a district; then read the flagged list and confirm every mandi lacking coordinates appears on it.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/epic-entity-signals.md, section Requirements (REQ-12, REQ-13)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase B
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, entity features
- horizon policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, storability and ceilings
