---
tracker_id: ""
id: 3
type: story
title: "Weather and futures join by origin date and a leak fails the build"
parent: "epic-entity-signals"
covers: ["REQ-17", "REQ-18", "REQ-19"]
okrs: []
invariants: ["INV-2"]
context: ["db/migrations/024_entity_exogenous.up.sql", "services/forecast/app/ingestion/datagov.py"]
after: [2]
assignee: ""
refined: true
hitl: false
risk: high
---

# Weather and futures join by origin date and a leak fails the build

## Description

District rainfall and temperature series with cumulative seasonal anomalies, and futures and forward-curve features with a missingness indicator, join only on or before the origin date. A feature carrying a source date later than the origin fails the build and the failure names the feature, the origin date and the source date.

## Requirements

- **REQ-17 — Rainfall series:** WHEN the feature store builds for an origin date, the feature store shall expose district rainfall dated on or before that origin date.
- **REQ-17 — Temperature series:** WHEN the feature store builds for an origin date, the feature store shall expose district temperature dated on or before that origin date.
- **REQ-17 — Cumulative seasonal anomaly:** WHEN the feature store builds for an origin date, the feature store shall expose the cumulative seasonal anomaly for rainfall and temperature.
- **REQ-18 — Futures and forward curve:** WHEN futures or a forward curve are available for the commodity, the feature store shall expose them as features.
- **REQ-18 — Missingness indicator:** IF no futures series covers the commodity, THEN the feature store shall expose a missingness indicator and leave the futures features NULL.
- **REQ-18 — No substitute series:** IF the commodity has no futures series, THEN the feature store shall not substitute another commodity's curve for it.
- **REQ-19 — Fail on a leak:** IF a feature carries a source date later than the origin date, THEN the build shall fail.
- **REQ-19 — Name the leak:** WHEN the build fails on a leak, the failure shall name the feature, the origin date and the source date.
- **REQ-19 — Gate every block:** WHEN the build completes, the gate shall have checked calendar, crop-season, festival, gap-age, MSP, weather and futures blocks rather than the external ones only.

## Invariants & Boundaries

- Binding invariants: `INV-2` (the platform excludes every feature, weather, seasonal and exogenous value dated after the origin)
- Must not change: the gate never downgrades a leak to a warning, and never repairs a leaking feature by shifting its date.
- Must not change: weather is district-grain per the PRD; if OQ-4 answers a different grain the affected feature is re-sliced, not silently re-grained.
- Open question carried: OQ-5 (futures scope — NCDEX only or MCX as well) decides which curves are exposed; until answered only the NCDEX curves already ingested are used.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-17 | A district with a rainfall and temperature series | Both exposed with cumulative seasonal anomalies, all dated on or before the origin | `pytest services/forecast/tests/test_features.py` |
| REQ-18 | A commodity with no futures series | Missingness indicator present and futures features NULL | Negative case in the same suite |
| REQ-19 | A feature planted with a source date after the origin | Build fails naming the feature, the origin date and the source date | `pytest services/forecast/tests/test_features.py -k leakage` |
| REQ-19 | A clean build | Gate reports every signal block checked | Gate report on a full build |

Verify: plant a feature dated one day after the origin, run the build, and confirm it fails with the feature name, the origin date and the source date in the message; then remove the plant, rebuild, and confirm the gate report lists every signal block.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/epic-entity-signals.md, section Requirements (REQ-17–REQ-19)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase B, §8 D4
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, exogenous blocks
- architecture — db/migrations/024_entity_exogenous.up.sql
