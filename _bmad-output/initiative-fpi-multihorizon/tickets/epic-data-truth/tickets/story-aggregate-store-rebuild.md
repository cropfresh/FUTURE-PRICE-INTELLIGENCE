---
tracker_id: ""
id: 5
type: story
title: "The aggregate store and gap ledger rebuild from the canonical price store in one gated write"
parent: "epic-data-truth"
covers: ["REQ-07", "REQ-08"]
okrs: ["OKR-4"]
invariants: ["INV-1", "INV-9"]
context: ["services/forecast/app/phase1/build_aggregates.py", "services/forecast/app/phase2/gaps.py", "db/init/003_daily_aggregates.sql", "db/init/011_gap_ledger.sql"]
after: [3, 4]
assignee: ""
refined: false
hitl: true
risk: high
---

# The aggregate store and gap ledger rebuild from the canonical price store in one gated write

## Description

The aggregate store was built from the legacy `public.mandi_prices` table (measured 2026-12-15: it accounts for 8,422,476 of the 31,822,877 canonical rows) and the gap ledger `calendar_gaps` is empty. Repoint `app/phase1/build_aggregates.py` off the legacy table onto `market_intel.mandi_prices`, then rebuild `daily_mandi_price_aggregates` and `calendar_gaps` from the canonical store in one approved bulk write so reconciliation reports zero difference for both stores.

## Requirements

- **REQ-07 — Gap ledger from the canonical store:** WHEN the rebuild completes, the platform shall record every missing calendar day from the canonical store as a verified upstream gap or an ingestion gap.
- **REQ-08 — Aggregate store reconciles:** WHEN the rebuild completes, the aggregate store shall report a row count equal to the canonical price store (difference 0).
- **REQ-08 — Gap ledger reconciles:** WHEN the rebuild completes, the gap ledger shall explain the canonical store's missing days (difference 0 in `reconcile.report()`).

## Invariants & Boundaries

- Binding invariants: `INV-1` (the seven-column tuple identifies exactly one price row), `INV-9` (the rebuild step's memory and planner settings apply to that step only).
- Must not change: price data, ingest paths, or the accuracy arithmetic — the rebuild republishes the same rows from the canonical store, it never recomputes MAPE/bias/direction.
- Must not change: `arrivals_tonnes` stays NULL when the source is empty (`INV-3`).
- Standing write policy: the rebuild is dry-run first and applied only after the user approves the bulk write in writing (`hitl`). `gaps.refresh` dry run 2026-12-15: 8,399,520 records / 57,720,832 gap-days, 577.1 s, rolled back.
- **Update 2026-12-16 — gap-ledger half applied** (user approved: "apply gap ledger"): `scripts/phase2_build.py --gaps` rebuilt `calendar_gaps` from the canonical store, rc=0 — 8,384,558 runs / 57,814,803 gap-days (8,328,891 `upstream_gap` + 55,667 `ingest_gap`); continuity `unclassed_gap_days` 308 on the top-200 frame. Remaining in this story: repoint `app/phase1/build_aggregates.py` off legacy and rebuild `daily_mandi_price_aggregates` (its own gated bulk write, not yet applied).

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-07 | Rebuild applied to the canonical store | `calendar_gaps` holds every missing day, each classed; `unclassed_gap_days` ≈ 293,817 (the ingest_gap residue) | `GET /admin/health` `continuity` block; `SELECT count(*) FROM market_intel.calendar_gaps` |
| REQ-08 | Rebuild applied to the canonical store | aggregate store `sum(observation_count)` equals canonical `count(*)` (difference 0) | `app/phase2/reconcile.py::report()` → `all_reconciled` true, every store difference 0 |
| REQ-08 | Rebuild re-run | Idempotent: second pass changes no row count | Re-run dry run after apply |

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/epic-data-truth.md, Requirements REQ-07/REQ-08
- handoff — PLAN.md Story 1.4 notes ("Story 1.5 handoff"); story 1.3 notes (gated ledger rebuild)
- architecture — services/forecast/app/phase1/build_aggregates.py
- architecture — services/forecast/app/phase2/gaps.py
- architecture — services/forecast/app/phase2/reconcile.py
