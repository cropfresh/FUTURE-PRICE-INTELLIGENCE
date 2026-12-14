---
tracker_id: ""
id: 3
type: story
title: "Every missing day is a classed gap and the continuity indicator reports the top-200"
parent: "epic-data-truth"
covers: ["REQ-07", "REQ-09"]
okrs: ["OKR-3"]
invariants: ["INV-9"]
context: ["db/migrations/018_gap_classification.up.sql", "services/forecast/app/phase2/gaps.py"]
after: [1]
assignee: ""
refined: true
hitl: true
risk: high
---

# Every missing day is a classed gap and the continuity indicator reports the top-200

## Description

Each calendar day a series should report and does not becomes a gap record classed as a verified upstream gap or an ingestion gap, and a daily continuity indicator reports the top-200 series against the 24-of-26-month bar with its unclassified residue. A person approves the ledger build before it writes against the live table.

## Requirements

- **REQ-07 — Record each missing day:** WHEN a series has no price row for a calendar day inside its reporting span, the platform shall record that day as a gap.
- **REQ-07 — Verified upstream gap:** IF the upstream snapshot also lacks that market and day, THEN the platform shall record the gap as a verified upstream gap.
- **REQ-07 — Ingestion gap:** IF the upstream snapshot holds that market and day, THEN the platform shall record the gap as an ingestion gap.
- **REQ-07 — No third class:** WHEN the platform records a gap, the platform shall class it as one of the two classes and never leave the class empty.
- **REQ-07 — Idempotent ledger:** WHEN the ledger build runs twice over the same span, the platform shall leave one gap record per series and day.
- **REQ-09 — Report the indicator:** WHEN the daily run finishes, the platform shall report the continuity indicator for the top-200 series.
- **REQ-09 (OKR-3) — Measure the bar:** WHEN the indicator reports, it shall state each series' covered months against the 24-of-the-last-26-month bar.
- **REQ-09 (OKR-3) — Name the residue:** WHEN the indicator reports, it shall state how many missing days remain unclassed, as zero when none do.

## Invariants & Boundaries

- Binding invariants: `INV-9` (the ledger build's memory and planner settings apply to that step only)
- Must not change: a gap record never becomes a price row and never carries a price; missing arrivals stay NULL, never zero (`INV-3`).
- Must not change: the reporting span of a series is not shortened to make coverage look better — each series is measured against its own first and last observed day.
- Sibling boundary: market identity must be resolved first, or one series is counted under two spellings; this story carries `after: [1]` for that reason.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-07 | A series with a known 5-day hole | Five gap records, one per day, each with a class | `pytest services/forecast/tests/test_phase1_dq.py` |
| REQ-07 | A day the upstream snapshot also lacks | Gap classed verified upstream | Upstream-snapshot comparison query |
| REQ-07 | A day upstream reported but the store lacks | Gap classed ingestion gap | Negative case in the same suite |
| REQ-07 | The ledger build run twice | Row count unchanged | Build twice, compare counts |
| REQ-09 (OKR-3) | A completed daily run | Indicator with the top-200 denominator, per-series months and the unclassed residue | Daily job output and the health read |

Verify: run the ledger build twice in dry run against the live database and confirm the second run writes nothing, then read the continuity indicator and confirm it reports the top-200 denominator, each series' months against the 24-of-26 bar, and the unclassed residue as a number.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/epic-data-truth.md, section Requirements (REQ-07, REQ-09)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A
- architecture — db/migrations/018_gap_classification.up.sql
- monitoring — docs/forecast/live_monitoring.md, continuity and gap sections
