---
tracker_id: ""
type: epic
title: "Entity hierarchy and leakage-safe signals"
parent: "initiative-fpi-multihorizon"
covers: ["CAP-2", "REQ-12", "REQ-13", "REQ-14", "REQ-15", "REQ-16", "REQ-17", "REQ-18", "REQ-19"]
okrs: ["OKR-3", "OKR-1"]
invariants: ["INV-2", "INV-3"]
sources:
  - "_bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md"
  - "_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md"
companions:
  - "_bmad-output/initiative-fpi-multihorizon/model-portfolio.md"
  - "_bmad-output/initiative-fpi-multihorizon/horizon-policy.md"
after: ["epic-data-truth"]
refined: true
risk: high
---

# Entity hierarchy and leakage-safe signals

## Description

Phase B of the brief (prd §4): give the engine something honest to learn from — product and geography dimensions with storability and maximum horizon, plus calendar, crop-season, gap-age, MSP, weather and futures signals, every one anchored on or before the origin date. Builds on the reconciled store from epic-data-truth.

## Outcome

Modellers get a feature store where a leak is a failed build that names the feature, not a silent accuracy inflation, and every commodity carries its storability class and safe horizon.

## Requirements

<!-- CAP-2 clauses copied verbatim from the parent initiative's Requirements section; the OKR tag names the OKR each clause moves. -->

- **REQ-12** (CAP-2): The platform shall link each commodity to its group, variety, grade, storability class, and maximum eligible horizon. (OKR-1)
- **REQ-13** (CAP-2): The platform shall link each mandi to its district, state, and coordinates where known, and flag mandis without coordinates.
- **REQ-14** (CAP-2): The feature store shall expose calendar, crop-season, festival, and gap-age signals anchored to the forecast origin date. (OKR-3)
- **REQ-15** (CAP-2): The platform shall record an arrivals-presence flag and never replace a missing arrival quantity with zero.
- **REQ-16** (CAP-2): The platform shall expose MSP floor and price-to-MSP ratio features indexed by effective marketing season.
- **REQ-17** (CAP-2): The platform shall expose district rainfall and temperature series, with cumulative seasonal anomalies, dated on or before the origin date.
- **REQ-18** (CAP-2): The platform shall expose futures and forward-curve features where available and a missingness indicator where absent.
- **REQ-19** (CAP-2): IF a feature carries a source date later than the origin date, THEN the build shall fail and name that feature.

## OKRs

<!-- Rows copied verbatim from the parent initiative's OKRs table; Owning Stories filled at slicing. -->

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent | How Measured | Owning Stories |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OKR-3 Data continuity (CAP-1, CAP-2) | Top-200 series reaching 24 of the last 26 months | 0 of 200; maximum 19 months; May, Jun, Aug, Sep, Oct 2026 empty | SLI reported daily and every missing day classified as verified upstream gap or ingestion gap | Every top-200 series not covered by a verified upstream gap reaches 24 of 26 months | Not stated — OQ-1 | Gap-age features join the gap ledger built in Phase A; SLI cadence unchanged | 2 |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 | Signal ablations inside the Phase C walk-forward benchmark; not measured standalone | 1 |

## Invariants

- **INV-2 — Leakage:** The platform shall exclude every feature, weather, seasonal, and exogenous value dated after the forecast origin date.
- **INV-3 — Null arrivals:** A missing arrival quantity shall remain NULL and never be stored, imputed, or aggregated as zero.

## Stories

| # | id | Story | Covers | After |
| --- | --- | --- | --- | --- |
| 1 | 1 | [Commodity and mandi dimensions](tickets/story-linked-dimensions.md) | REQ-12, REQ-13 | — |
| 2 | 2 | [Calendar, arrivals and MSP signals](tickets/story-calendar-arrivals-msp.md) | REQ-14, REQ-15, REQ-16 | 1 |
| 3 | 3 | [Weather, futures and the leakage gate](tickets/story-weather-futures-leakage-gate.md) | REQ-17, REQ-18, REQ-19 | 2 |

## Done when

- A feature whose source date is after the forecast origin fails the build and names the feature, the origin date and the source date.
- Every commodity carries group, variety, grade, storability class and maximum safe horizon in linked dimensions.
- Calendar, crop-season, festival, gap-age, MSP, weather and futures signals join by origin-anchored keys only.
- A missing arrival quantity stays NULL with its own presence flag through every transform.

## Boundaries

- Non-goal: no model training or horizon serving here — the engine consumes this store in Phase C.
- Touch point: `msp_series` — source of record for MSP (prd §8 D3); owner: epic-entity-signals.
- Touch point: NASA POWER weather — state-level source (prd §8 D4); owner: epic-entity-signals.
- Sibling boundary: the gap ledger it joins is built by epic-data-truth.
- Sibling boundary: the maximum eligible horizon written here is enforced as a refusal by epic-horizon-policy; this epic records the ceiling, it does not enforce it.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/initiative-fpi-multihorizon.md, section Capabilities (CAP-2)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase B, §8 D3–D4
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, feature blocks
- horizon policy — _bmad-output/initiative-fpi-multihorizon/horizon-policy.md, storability and ceilings

## Notes

- **Decision (2026-12-14, slicing):** three stories, split by what a person can verify in one sitting — the dimensions, the cheap origin-anchored signals, then the external signals together with the leakage gate. The gate ships with the external signals because weather and futures are the features that actually leak; a separate gate story would be a horizontal slice with nothing to prove on its own.
- **Decision (2026-12-14, slicing):** REQ-15 (arrivals-presence flag, never zero) sits in story 2 with the other origin-anchored signals rather than in story 1, because it is a property of the feature rows, not of the dimension.
- Open question: OQ-3 (spice class) and OQ-4 (weather grain) are still open on the initiative. Story 1 assumes one storability class per commodity, story 3 assumes district-grain weather as the PRD states; if either is answered differently the affected story is re-sliced, not rewritten in place.
- Open question: Excellent bands for all OKRs are unset — carried as OQ-1 on the initiative.
