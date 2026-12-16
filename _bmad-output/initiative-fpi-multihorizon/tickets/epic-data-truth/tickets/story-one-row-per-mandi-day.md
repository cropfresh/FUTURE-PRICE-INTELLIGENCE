---
tracker_id: ""
id: 2
type: story
title: "One price row per business key, every market spelling resolved, provenance kept"
parent: "epic-data-truth"
covers: ["REQ-04", "REQ-05", "REQ-06"]
okrs: []
invariants: ["INV-1", "INV-9"]
context: ["services/forecast/app/phase2/canonical.py", "services/forecast/app/phase2/hygiene.py", "db/migrations/019_mandi_prices_dedupe.up.sql", "db/migrations/020_market_identity.up.sql", "db/migrations/030_grade_group_td2_faq.up.sql"]
after: []
assignee: ""
refined: true
hitl: true
risk: high
---

# One price row per business key, every market spelling resolved, provenance kept

## Description

Every raw market spelling resolves to exactly one market identity before a price row is stored; when two source files carry the same business key the store keeps one row, records the duplicate it dropped, and keeps each contributing source file's provenance. A person approves the collapse write before it runs against the live table.

## Requirements

- **REQ-04 — Resolve before storing:** WHEN the platform stores a price row, the platform shall resolve the raw market spelling to exactly one market identity first.
- **REQ-04 — Same market, one identity:** WHEN two raw spellings name the same market, the platform shall resolve both to the same market identity.
- **REQ-04 — Unresolved blocks the write:** IF a raw market spelling has no identity, THEN the platform shall refuse to store that row and report the spelling.
- **REQ-05 — Keep one row:** IF two source files carry one business key, THEN the platform shall keep one price row for that business key.
- **REQ-05 — Record the duplicate:** WHEN the platform drops a duplicate, the platform shall record the dropped row and the source file it came from.
- **REQ-05 — Deterministic survivor:** WHEN duplicate rows disagree on price, the platform shall choose the survivor by a stated deterministic rule and record that choice.
- **REQ-06 — Keep every source file:** WHEN multiple source files contribute the same business key, the platform shall retain the source file of each contribution.
- **REQ-06 — Provenance survives the collapse:** WHEN the platform keeps one row for that key, the platform shall keep every contributing source file's provenance on the surviving row.

## Invariants & Boundaries

- Binding invariants: `INV-1` (the seven-column tuple identifies exactly one price row), `INV-9` (the collapse step's memory and planner settings apply to that step only)
- Must not change: `arrivals_tonnes` stays NULL when the source is empty — never coerced to zero (`INV-3`).
- Must not change: the raw landing tables. This story adds identity resolution and collapse on top of them; it does not rewrite what was landed.
- Standing write policy: the collapse runs as a dry run until the user approves the write in writing.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-04 | Two raw spellings of the same mandi | Both resolve to one market identity | `pytest services/forecast/tests/test_phase2_canonicalization.py` |
| REQ-04 | A raw market spelling with no identity | Row refused and the spelling reported | Negative case in the same suite |
| REQ-05 | Two source files carrying one business key | One price row; the dropped duplicate recorded with its source file | `pytest services/forecast/tests/test_phase_k2_identity.py` |
| REQ-05 | Duplicates disagreeing on price | Survivor chosen by the stated rule and recorded | Provenance query after a dry run |
| REQ-06 | Two source files contributing one key | Surviving row carries both source files' provenance | Provenance query after a dry run |
| INV-1 | The full canonical table | Zero business keys holding more than one row | Duplicate-key count query, expected 0 |

Verify: run the duplicate-key count query against the canonical store and confirm it returns 0, then run the provenance query and confirm every collapsed key names all of its contributing source files.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/epic-data-truth.md, section Requirements (REQ-04–REQ-06)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A, §8 D2
- architecture — db/migrations/020_market_identity.up.sql
- architecture — db/migrations/019_mandi_prices_dedupe.up.sql
- migration — db/migrations/030_grade_group_td2_faq.up.sql (2026-12-14, applied): adds the missing `grade_group_map` row `td 2(faq)` → `faq_local` for the one 2026-09-17 "TD 2 (FAQ)" backfill row so `test_every_grade_in_prices_has_a_group` passes; idempotent (`ON CONFLICT DO NOTHING`), reset by its `.down.sql`. Resolves deferred-work D2 (traceability only; no code change).
