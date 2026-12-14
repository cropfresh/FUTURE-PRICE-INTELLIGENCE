---
tracker_id: ""
id: 3
type: story
title: "A champion chosen out of time, or the naive baseline served instead"
parent: "epic-horizon-engine"
covers: ["REQ-25", "REQ-26"]
okrs: ["OKR-6"]
invariants: ["INV-2", "INV-9"]
context: ["services/forecast/app/forecasting/selection.py", "_bmad-output/initiative-fpi-multihorizon/model-portfolio.md"]
after: [1, 2]
assignee: ""
refined: true
hitl: false
risk: high
---

# A champion chosen out of time, or the naive baseline served instead

## Description

Each entity and horizon carries the lowest-error candidate on out-of-time walk-forward validation, and a pair whose best candidate does not beat its naive baseline is served the baseline with that choice recorded.

## Requirements

- **REQ-25 — Lowest-error candidate wins:** WHEN selection runs for an entity and horizon, the selection shall record the lowest-error candidate on out-of-time walk-forward validation as that pair's champion.
- **REQ-25 — Out of time only:** WHEN selection compares candidates, the selection shall use folds the candidates were not trained on.
- **REQ-25 — Record the evidence:** WHEN a champion is recorded, the selection shall record the fold set and the error it won on.
- **REQ-25 (OKR-6) — Every served pair has a champion:** WHEN selection completes, every served pair shall carry a recorded champion.
- **REQ-25 (OKR-6) — Report coverage:** WHEN selection completes, the selection shall report the share of served pairs carrying a champion.
- **REQ-26 — Baseline when nothing wins:** IF no candidate beats the naive baseline, THEN the platform shall serve the baseline for that pair.
- **REQ-26 — Record that choice:** WHEN the platform serves the baseline in place of a candidate, the platform shall record that the baseline was served and why.

## Invariants & Boundaries

- Binding invariants: `INV-2` (selection uses only out-of-time folds whose features are dated on or before each origin), `INV-9` (the selection step's memory and planner settings apply to that step only)
- Must not change: a champion is never chosen on in-sample error, and a tie is broken by the stated rule rather than by insertion order.
- Must not change: serving the baseline is recorded as a served outcome, not as a failure to be retried silently.
- Sibling boundary: the floors that turn a champion's error into a served or unsupported verdict belong to epic-horizon-policy; this story records the champion, it does not gate on accuracy.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-25 | A completed selection run | Every served pair carries a champion with its fold set and error | `pytest services/forecast/tests/test_phase3_models.py` |
| REQ-25 (OKR-6) | The champion registry joined to served pairs | Coverage reported as a share, 100 % when every pair is covered | Champion registry query |
| REQ-26 | A pair whose best candidate loses to naive | Baseline served and the choice recorded with its reason | Negative case in the same suite |
| REQ-26 | The served output for that pair | The served value traces to the baseline, not the losing candidate | Persisted forecast comparison |

Verify: run selection and confirm the coverage report shows every served pair carrying a champion, then confirm at least one pair where the baseline was served carries a recorded reason naming the losing candidate.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/epic-horizon-engine.md, section Requirements (REQ-25, REQ-26)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase C
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, champion selection
