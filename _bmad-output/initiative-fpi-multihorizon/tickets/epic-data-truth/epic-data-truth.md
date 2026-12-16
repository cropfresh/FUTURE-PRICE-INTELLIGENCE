---
tracker_id: ""
type: epic
title: "Data truth and ingestion continuity"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-1", "REQ-01", "REQ-02", "REQ-03", "REQ-04", "REQ-05", "REQ-06", "REQ-07", "REQ-08", "REQ-09", "REQ-10", "REQ-11"]
okrs: ["OKR-2", "OKR-3", "OKR-4"]
invariants: ["INV-1", "INV-5", "INV-9"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/api-contract.md"
after: []
refined: true
risk: high
---

# Data truth and ingestion continuity

## Description

Phase A of the brief (prd §4): make the store and the scoreboard trustworthy before any model work rests on them. Every scored forecast carries its error fields, every raw market spelling resolves to one market, every missing calendar day is a recorded gap with its class, and the data-quality, gap-ledger and aggregate stores report the same row count as the canonical price store.

## Outcome

Analysts and every later phase can trust the numbers: scored forecasts all carry their error fields, the stores reconcile to the canonical price store by row count, and the continuity indicator names coverage over the top-200 series with each missing day classed as a verified upstream gap or an ingestion gap.

## Requirements

<!-- CAP-1 clauses copied verbatim from the parent initiative's Requirements section; the OKR tag names the OKR each clause moves. -->

- **REQ-01** (CAP-1): The evaluation job shall persist percent error, signed bias, directional outcome, and horizon bucket for every scored forecast. (OKR-2)
- **REQ-02** (CAP-1): IF a scored forecast lacks error metrics, THEN the platform shall backfill them from observed prices before publishing accuracy. (OKR-2)
- **REQ-03** (CAP-1): The platform shall publish a reproducible diagnostic that names the measured cause of any live-versus-backtest error divergence. (OKR-2)
- **REQ-04** (CAP-1): The platform shall resolve every raw market spelling to exactly one market identity before storing a price row.
- **REQ-05** (CAP-1): IF two source files carry one business key, THEN the platform shall keep one price row and record the duplicate.
- **REQ-06** (CAP-1): The platform shall retain source-file provenance for each price row when multiple sources contribute the same business key.
- **REQ-07** (CAP-1): The platform shall record each missing calendar day as a verified upstream gap or an ingestion gap. (OKR-3)
- **REQ-08** (CAP-1): The data-quality, gap-ledger, and aggregate stores shall report row counts equal to the canonical price store. (OKR-4)
- **REQ-09** (CAP-1): The platform shall report a continuity indicator for the top-200 series covering at least 24 of the last 26 months. (OKR-3)
- **REQ-10** (CAP-1): Farmer-facing reads shall read the canonical price store and never the legacy price table.
- **REQ-11** (CAP-1): The accuracy summary shall report ingestion freshness and evaluated-forecast count from the live canonical store. (OKR-4)

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table; Owning Stories filled at slicing. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-2 Evaluation honesty (CAP-1) | Share of scored forecasts carrying percent error, bias, direction and bucket | 559 rows; 0 null `pct_error`, 1 null `direction_correct`, 7 null lead bucket | 100 % of scored rows carry all four fields; backfill covers the residue | Not stated — OQ-1 | Not stated — OQ-1 | `forecast_evaluations` field-population query after each daily run | 1 |
| OKR-3 Data continuity (CAP-1, CAP-2) | Top-200 series reaching 24 of the last 26 months | 0 of 200; maximum 19 months; May, Jun, Aug, Sep, Oct 2026 empty | SLI reported daily and every missing day classified as verified upstream gap or ingestion gap | Every top-200 series not covered by a verified upstream gap reaches 24 of 26 months | Not stated — OQ-1 | Gap-age features join the gap ledger built in Phase A; SLI cadence unchanged | 3 |
| OKR-4 Store reconciliation (CAP-1) | Mart rows differing from the canonical store, and freshness of published accuracy | Mart/aggregate delta unmeasured; accuracy figure freshness unstated | Zero mart rows differ from the canonical store; every accuracy figure states its freshness and completeness | Not stated — OQ-1 | Not stated — OQ-1 | Reconciliation query per mart; freshness fields on the accuracy response | 4 |

## Invariants

- **INV-1 — Business key:** The tuple of state, district, market, arrival date, commodity, variety, and grade shall identify exactly one price row.
- **INV-5 — As-of honesty:** IF a forecast rests on data older than the current run, THEN the response shall carry its as-of date and stale flag.
- **INV-9 — Analytical scope:** IF a step is scoped for heavy analysis, THEN its memory and planner settings shall apply to that step only.

## Stories

| # | id | Story | Covers | After |
| --- | --- | --- | --- | --- |
| 1 | 1 | [Honest evaluation record](tickets/story-honest-evaluation.md) | REQ-01, REQ-02, REQ-03 | — |
| 2 | 2 | [One row per mandi-day](tickets/story-one-row-per-mandi-day.md) | REQ-04, REQ-05, REQ-06 | — |
| 3 | 3 | [Gap ledger and continuity indicator](tickets/story-gap-ledger-continuity.md) | REQ-07, REQ-09 | 1 |
| 4 | 4 | [Reconciled stores and canonical reads](tickets/story-reconciled-canonical-store.md) | REQ-08, REQ-10, REQ-11 | 1, 2 |
| 5 | 5 | [Aggregate store and gap ledger rebuild from canonical](tickets/story-aggregate-store-rebuild.md) | REQ-07, REQ-08 | 3, 4 |

## Done when

- Every scored row in `forecast_evaluations` carries percent error, signed bias, directional outcome and lead-days bucket (OKR-2 Passable).
- Every raw market spelling resolves to exactly one market identity before a price row is stored, and a business key present in two source files keeps one price row with the duplicate and its source-file provenance recorded (REQ-04–REQ-06, INV-1).
- Every missing calendar day is recorded as a verified upstream gap or an ingestion gap, and the continuity indicator reports the top-200 series against the 24-of-26-month bar (REQ-07, REQ-09, OKR-3 Passable).
- The data-quality, gap-ledger and aggregate stores report row counts equal to the canonical price store, farmer-facing reads never touch the legacy price table, and the accuracy summary reports ingestion freshness and evaluated-forecast count (REQ-08, REQ-10, REQ-11, OKR-4 Passable).

## Boundaries

- Non-goal: no entity enrichment, storability class or exogenous signal here — those are epic-entity-signals.
- Non-goal: no model or horizon work here — the engine consumes this store in epic-horizon-engine.
- Touch point: `forecast_evaluations` schema — source of record for scoring (prd §8 D2); owner: epic-data-truth.
- Touch point: the gap ledger table — read by epic-entity-signals for gap-age features; owner: epic-data-truth.
- Standing write policy: database writes during this epic are dry-run only until the user approves a bulk load in writing. Each story's `hitl` step is that approval.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-1)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A, §8 D2
- api contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, accuracy and health reads
- monitoring — docs/forecast/live_monitoring.md, evaluation integrity and SLO sections

## Notes

- **Decision (2026-12-14, slicing):** four stories, not three. Identity and duplicate handling (REQ-04–06) and continuity accounting (REQ-07, REQ-09) are separate end-to-end journeys: the gap ledger cannot class a missing day until the market identity is resolved, so story 3 carries `after: [1]` rather than merging into one unverifiable story.
- **Decision (2026-12-14, slicing):** REQ-11 (accuracy summary freshness and evaluated-forecast count) lands in story 4 with REQ-08 and REQ-10, because all three are properties of the served and reported store rather than of the scoring row.
- **Correction (2026-12-14):** an earlier draft of this section paraphrased REQ-04–REQ-11 and described INV-5 and INV-9 by invented names. Both are now the parent's exact text; the earlier wording was never used to slice a story.
- **Assumption:** the 559-row evaluation baseline is the count at 2026-12-14 and moves as the daily job scores; the OKR is measured as a share, not an absolute.
- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative. It blocks no story: every Passable band is stated.
