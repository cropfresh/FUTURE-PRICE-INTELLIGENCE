---
tracker_id: ""
id: 4
type: story
title: "Stores reconcile to the canonical row count and farmer reads never touch legacy"
parent: "epic-data-truth"
covers: ["REQ-08", "REQ-10", "REQ-11"]
okrs: ["OKR-4"]
invariants: ["INV-5"]
context: ["services/forecast/app/market.py", "services/forecast/app/main.py", "services/forecast/app/phase1/build_aggregates.py"]
after: [1, 2]
assignee: ""
refined: true
hitl: false
risk: medium
---

# Stores reconcile to the canonical row count and farmer reads never touch legacy

## Description

The data-quality, gap-ledger and aggregate stores report row counts equal to the canonical price store, farmer-facing reads come from the canonical store and never the legacy table, and the accuracy summary reports ingestion freshness and evaluated-forecast count. This is the read-side proof that the earlier three stories held.

## Requirements

- **REQ-08 — Compare the three stores:** WHEN the reconciliation check runs, the platform shall compare the data-quality, gap-ledger and aggregate store row counts to the canonical price store.
- **REQ-08 — Report the delta:** WHEN a store's count differs, the platform shall report that store, its count, the canonical count and the difference.
- **REQ-08 — Zero delta on a healthy store:** WHEN reconciliation completes on a healthy store, the platform shall report zero difference for each of the three stores.
- **REQ-10 — Canonical only:** WHEN a farmer-facing read serves a price, the platform shall read it from the canonical price store.
- **REQ-10 — Never legacy:** IF a farmer-facing read would resolve to the legacy price table, THEN the platform shall fail the read rather than serve it.
- **REQ-11 — Report freshness:** WHEN the accuracy summary is served, it shall report ingestion freshness read from the live canonical store.
- **REQ-11 — Report the count:** WHEN the accuracy summary is served, it shall report the evaluated-forecast count read from the live canonical store.
- **REQ-11 (OKR-4) — Stale is flagged:** IF the ingestion is older than the freshness budget, THEN the summary shall carry the stale flag and its as-of date, never a live label.

## Invariants & Boundaries

- Binding invariants: `INV-5` (as-of honesty — a summary resting on older data carries its as-of date and stale flag)
- Must not change: stale data is flagged, never hidden — a failed job serves the last known figure with its as-of date.
- Must not change: the accuracy arithmetic; this story adds reconciliation and provenance to what is published, it does not recompute the figure.
- Must not change: the advisory framing — no published figure is presented as a trading or price guarantee (`INV-4`).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-08 | A healthy reconciled store | Zero difference for each of the three stores | Reconciliation query per store |
| REQ-08 | One store's count deliberately altered | Report names the store, its count, the canonical count and the difference | Negative case against a scratch copy |
| REQ-10 | A farmer-facing price read | Rows trace to the canonical price store | `pytest services/forecast/tests/test_market_api.py` |
| REQ-10 | A read pointed at the legacy table | Read fails rather than serving | Negative case in the same suite |
| REQ-11 | An accuracy summary on current data | Response carries ingestion freshness and the evaluated-forecast count | `pytest services/forecast/tests/test_market_api.py -k accuracy` |
| REQ-11 (OKR-4) | An accuracy summary on data past its freshness budget | Response carries the stale flag and as-of date | Negative case in the same suite |

Verify: call the accuracy summary against the live service and confirm it reports ingestion freshness and the evaluated-forecast count, then run the reconciliation query and confirm zero difference for the data-quality, gap-ledger and aggregate stores.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/epic-data-truth.md, section Requirements (REQ-08, REQ-10, REQ-11)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, accuracy and health reads
- monitoring — docs/forecast/live_monitoring.md, freshness budget
