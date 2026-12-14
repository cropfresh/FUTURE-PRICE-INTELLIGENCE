---
tracker_id: ""
type: epic
title: "Data truth and ingestion continuity"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-1"]
okrs: ["OKR-2", "OKR-3", "OKR-4"]
invariants: ["INV-1", "INV-5", "INV-9"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions: []
after: []
refined: false
risk: high
---

# Data truth and ingestion continuity

## Description

Phase A of the brief (prd §4): make the store and its evaluation record trustworthy before any model work. Every later accuracy claim rests on data that reconciles and an evaluation that is computed, not inherited — see [prd](../../prd-multihorizon-forecasting.md) §4 Phase A and the measured baseline in §5.

## Outcome

Analysts and every later phase can trust the numbers: scored forecasts all carry their error fields, the marts reconcile to the canonical price store, and the continuity SLI reports daily over the top-200 series.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-2 Evaluation honesty (CAP-1) | Share of scored forecasts carrying percent error, bias, direction and bucket | 559 rows; 0 null `pct_error`, 1 null `direction_correct`; live and backtest error never reconciled | 100 % of scored rows carry all four fields | 100 % plus a published diagnostic naming the live-versus-backtest divergence cause | Not stated — OQ-1 | SQL count of null `pct_error` / `direction_correct` / `lead_days` on `forecast_evaluations` after each scoring run | — |
| OKR-3 Data continuity (CAP-1, CAP-2) | Top-200 series reaching 24 of the last 26 months | 0 of 200; maximum 19 months; May, Jun, Aug, Sep, Oct 2026 empty | SLI reported daily and every missing day classified as verified upstream gap or ingestion gap | Every top-200 series not covered by a verified upstream gap reaches 24 of 26 months | Not stated — OQ-1 | Continuity SLI computed at the daily 22:00 IST run over the top-200 series | — |
| OKR-4 Store reconciliation (CAP-1) | Row-count delta between the marts and the canonical price store | Mart sum 28,331,822 against store 28,346,419 — 14,597 rows behind | Delta zero after each rebuild | Delta zero and no farmer-facing read against the legacy table | Not stated — OQ-1 | Row-count delta query marts vs `market_intel.mandi_prices` after each rebuild | — |

## Invariants

- **INV-1 — Business key:** The tuple of state, district, market, arrival date, commodity, variety, and grade shall identify exactly one price row.
- **INV-5 — As-of honesty:** IF a forecast rests on data older than the current run, THEN the response shall carry its as-of date and stale flag.
- **INV-9 — Analytical scope:** IF a step is scoped for heavy analysis, THEN its memory and planner settings shall apply to that step only.

## Done when

- Every scored row in `forecast_evaluations` carries percent error, signed bias, directional outcome and lead-days bucket (OKR-2 Passable).
- A fresh reconciliation run shows a row-count delta of zero between the marts and `market_intel.mandi_prices` (OKR-4 Passable).
- The continuity SLI reports over the top-200 series daily and every missing day is classified as verified upstream gap or ingestion gap (OKR-3 Passable).
- The diagnostic script re-derives the measured live-versus-backtest divergence cause from stored data alone (OKR-2 Good).

## Boundaries

- Non-goal: no new model, endpoint or dashboard behaviour ships in this epic (Phases B–F own those).
- Touch point: `public.forecast_evaluations` — schema repair and backfill surface; owner: epic-data-truth.
- Touch point: legacy `public.mandi_prices` — read-only during repair; owner: epic-data-truth.
- Sibling boundary: entity and feature tables are epic-entity-signals; this epic only hands over a reconciled canonical store.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-1)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A, §5 measured baseline, §8 D5

## Notes

- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative; floors arrive with Phase D decisions.
