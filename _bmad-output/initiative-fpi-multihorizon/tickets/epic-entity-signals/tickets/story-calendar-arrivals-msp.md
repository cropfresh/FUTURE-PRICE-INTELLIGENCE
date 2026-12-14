---
tracker_id: ""
id: 2
type: story
title: "Calendar, crop-season, festival, gap-age, arrivals-presence and MSP features join by origin date"
parent: "epic-entity-signals"
covers: ["REQ-14", "REQ-15", "REQ-16"]
okrs: ["OKR-3"]
invariants: ["INV-2", "INV-3"]
context: ["db/migrations/024_entity_exogenous.up.sql", "services/forecast/app/phase2/quality.py"]
after: [1]
assignee: ""
refined: true
hitl: false
risk: medium
---

# Calendar, crop-season, festival, gap-age, arrivals-presence and MSP features join by origin date

## Description

The feature store exposes calendar, crop-season, festival and gap-age signals plus an arrivals-presence flag and MSP floor and price-to-MSP ratio, every one anchored to the forecast origin date, with a missing arrival quantity kept NULL. These are the cheap signals: no external fetch, and each is derivable from the store or a loaded table.

## Requirements

- **REQ-14 — Calendar signals:** WHEN the feature store builds for an origin date, the feature store shall expose day-of-week, month, quarter and days-to-month-end anchored to that origin date.
- **REQ-14 — Crop-season signals:** WHEN the feature store builds for an origin date, the feature store shall expose the crop-season phase for the commodity at that origin date.
- **REQ-14 — Festival signals:** WHEN the feature store builds for an origin date, the store shall expose days to the next and previous festival for the commodity's region.
- **REQ-14 — Gap-age signals:** WHEN the feature store builds for an origin date, the store shall expose that series' gap age from the gap ledger.
- **REQ-15 — Presence flag:** WHEN the feature store builds a row, the feature store shall record an arrivals-presence flag for that row.
- **REQ-15 — Never zero:** WHEN the source arrival quantity is missing, the feature store shall keep it NULL and never store, impute or aggregate it as zero.
- **REQ-15 — Presence agrees with the value:** IF the presence flag is false, THEN the arrival quantity shall be NULL.
- **REQ-15 — No ratio from a false flag:** IF the presence flag is false, THEN the feature store shall leave any derived ratio NULL.
- **REQ-16 — MSP floor:** WHEN the feature store builds for an origin date, the store shall expose the MSP floor of the effective marketing season covering that date.
- **REQ-16 — Price-to-MSP ratio:** WHEN both a price and its MSP floor exist for a row, the feature store shall expose their ratio.
- **REQ-16 — No ratio without a floor:** IF no MSP floor covers the origin date, THEN the feature store shall leave the ratio NULL rather than substitute a neighbouring season's floor.

## Invariants & Boundaries

- Binding invariants: `INV-2` (leakage — every signal here is dated on or before the origin), `INV-3` (a missing arrival quantity stays NULL, never zero)
- Must not change: no imputation of arrivals, at any transform, including inside aggregates.
- Sibling boundary: the gap ledger read here is built by epic-data-truth story 3; this story reads it and never writes it.
- Open question carried: OQ-3 (spice class) decides whether spice commodities get their own season calendar; until answered they follow their group's calendar.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-14 | A sampled origin date for one series | Calendar, crop-season, festival and gap-age features all present and dated on or before the origin | `pytest services/forecast/tests/test_features.py` |
| REQ-15 | A source row with a missing arrival quantity | Presence flag false and arrival quantity still NULL | Null-arrivals query after a build |
| REQ-15 | An aggregate over rows with missing arrivals | Aggregate excludes them rather than counting them as zero | Aggregate cross-check against the canonical store |
| REQ-16 | An origin date inside a marketing season | MSP floor and price-to-MSP ratio present | `pytest services/forecast/tests/test_features.py` |
| REQ-16 | An origin date no MSP season covers | Ratio NULL, no substituted floor | Negative case in the same suite |

Verify: run the feature build for one sampled origin date and confirm every listed signal is present, the count of rows with a NULL arrival quantity is unchanged by the build, and no price-to-MSP ratio exists without a covering MSP season.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/epic-entity-signals.md, section Requirements (REQ-14–REQ-16)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase B, §8 D3
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, calendar and policy features
- architecture — db/migrations/024_entity_exogenous.up.sql
