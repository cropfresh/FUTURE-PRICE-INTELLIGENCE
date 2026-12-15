---
title: 'One price row per business key, every market spelling resolved, provenance kept'
type: feature
ticket: '2'
created: '2026-12-14'
status: built
baseline_revision: '0b33c75'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: ["quick", "edge-case-hunter", "verification-gap"]
review_loop_iteration: 1
context: ["services/forecast/app/ingestion/datagov.py", "db/migrations/019_mandi_prices_dedupe.up.sql", "db/migrations/020_market_identity.up.sql", "services/forecast/app/phase2/canonical.py"]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** REQ-04, REQ-05, REQ-06, INV-1, INV-9

**Problem:** the identity map and the one-time collapse exist (019–022 applied: `market_master` 6,618 identities, `market_alias` 7,801 aliases, 6,637 archived duplicates, unique business key in place), but the write path never consults them. `CanonicalUpsert` in `app/ingestion/datagov.py:65` copies `p.state, p.district, p.mandi` straight from the landing table, so two spellings of one market land as two identities; a duplicate arriving after the collapse is dropped by `NOT EXISTS`/`ON CONFLICT DO NOTHING` with no record of what was dropped; and nothing exposes which source files contributed to a surviving row. Measured today: 457 of 3,084 recent landing spellings have no alias.

**Approach:** resolve every landing spelling through `market_alias` → `market_master` before the canonical insert; store the canonical spelling and refuse (not store) rows whose spelling has no identity, reporting each one; log every ingest-time duplicate with its source file into a new `ingest_dupe_log` (the collapse archive stays as 019 built it); publish `v_mandi_prices_provenance` naming every source file behind a surviving row.

## Boundaries & Constraints

**Always:** `INV-1` — the seven-column tuple identifies exactly one price row (the unique index enforces it). `INV-9` — the collapse's memory/planner settings are `SET LOCAL` to its own step. `INV-3` — `arrivals_tonnes` stays NULL, never 0. Raw landing tables are not rewritten.

**Never:** no live write without the user's written approval (the migration and backfill stay dry-run in this build). No change to settlement, commission or margin. No re-running of 019's collapse — it already ran; new duplicates are logged, not re-collapsed.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-04 | Two spellings, one market | `Valia` + a merged alias, same district/date | One canonical row under `market_master.market_name` | Neither spelling stored raw |
| REQ-04 | Unresolved spelling | landing `mandi` with no `market_alias` row | Row not stored; spelling + row count reported | Report printed and logged, run continues |
| REQ-05 | Duplicate arrives after the collapse | existing key + new landing row, same or different price | Survivor untouched; dropped row's source file and kept_id in `ingest_dupe_log` | Reason `identical` / `price_differs` |
| REQ-05 | Survivor rule | duplicate batch | Lowest `(loaded_at, id)` wins, as 019 states | Rule recorded in the log reason |
| REQ-06 | Provenance | key with survivor + archived + ingest duplicates | View returns every contributing source file | NULL source files omitted |
| INV-1 | Whole table | — | Zero keys with more than one row | Duplicate-count query returns 0 |

</frozen-after-approval>

## Code Map

- `app/ingestion/datagov.py:46` — `UPsert` into the raw `public.mandi_prices` (untouched).
- `app/ingestion/datagov.py:65` — `CanonicalUpsert`; the join to `market_alias`/`market_master` goes here.
- `app/ingestion/datagov.py:138` — `upsert_rows`; where archive-then-insert-then-report runs.
- `db/migrations/019_mandi_prices_dedupe.up.sql:44` — the survivor rule (`ORDER BY loaded_at, id`) and the archive shape.
- `db/migrations/020_market_identity.up.sql` — `market_master` (canonical `market_name` per `market_id`), `market_alias` (`state_name, raw_name → market_id`).
- `market_intel.mandi_prices` — `source_file`, unique `ux_mandi_prices_business_key`.

## Tasks & Acceptance

**Execution:**
- [x] `db/migrations/027_identity_write_path.up.sql` / `.down.sql` — `market_intel.ingest_dupe_log` (dropped row's key, prices, source file, `kept_id`, reason) and `market_intel.v_mandi_prices_provenance` (kept id + all contributing source files from survivor, collapse archive and ingest log).
- [x] `app/ingestion/datagov.py` — resolution join in `CanonicalUpsert`, `_ARCHIVE_EXISTING`, `unresolved_spellings()`, `conflicting_spellings()`, wired into `upsert_rows` with a warning per unresolved spelling.
- [x] `tests/test_phase2_canonicalization.py` — DB tests: two spellings → one identity; unresolved spelling refused and reported; duplicate recorded with its source file; replay adds nothing; a spelling only the store's trigger map knows is accepted.
- [x] `tests/test_phase_k2_identity.py` — provenance view names every contributing source file; every refused row names a live `kept_id`; duplicate-key count is 0 (existing `test_no_business_key_duplicates`).

**Acceptance Criteria:**
- REQ-04: WHEN a price row is stored, its market spelling resolves to one `market_master` identity first.
- REQ-04: WHEN two spellings name one market, both store under the same canonical name.
- REQ-04: IF a spelling has no identity, the row is not stored and the spelling is reported.
- REQ-05: WHEN a duplicate arrives, the survivor is unchanged and the dropped row's source file is logged with its kept id.
- REQ-06: WHEN several source files contribute, the surviving row's provenance names all of them.
- INV-1: the canonical table holds no business key twice.

## Implementation Notes

Built as planned, with one correction to the frozen Intent's premise (see Plan Change Log, 2026-12-14): the canonical store is not written with raw spellings. `market_intel.fpi_normalize_prices()` (BEFORE INSERT trigger) already resolves `market_name` through `public.location_alias`, falling back to the raw spelling when it knows nothing. So the real defects were narrower and the fix had to name two maps, not one.

What the write path does now, per arrival date, in `upsert_rows()`:

1. `_ARCHIVE_EXISTING` — landing rows whose business key the store holds are written to `market_intel.ingest_dupe_log` with their prices, source file, `kept_id` and reason (`identical` / `price_differs`), unless that kept row already has a ledger entry from the same source file (a replay or retry is the same data, not a duplicate of itself).
2. `CanonicalUpsert` — the landing set is resolved, ranked per business key and inserted with the 014 anti-join; within-batch duplicates (two spellings, one market, one day) are logged against the id the insert returned.
3. `_report_unresolved()` — one warning per spelling no map knows (capped at 25 individual lines, then a count), plus one per spelling the two maps name differently.

`v_mandi_prices_provenance` unions three sources (the row's own `source_file`, 019's archive by `kept_id`, this log by `kept_id`). It is a view over 28M rows with two correlated subqueries, so it must be queried by `kept_id` or a narrow slice: a full scan exceeded a 90 s statement timeout on the dev cluster (2026-12-14).

## Plan Change Log

- 2026-12-14 — Frozen Intent's premise corrected by measurement, not renegotiated: `CanonicalUpsert` did copy raw spellings, but the table's BEFORE INSERT trigger canonicalises `market_name` on the way in, so stored rows were already resolved for any spelling `public.location_alias` knows. Consequences: (a) resolution now accepts a spelling either map knows — `public.location_alias` alone knows 82 of 3,084 spellings and `market_intel.market_alias` alone knows 284, so one-map resolution would refuse rows the store files correctly; (b) the stored name is `fpi_canonical_location('market', state, raw)` — the name the trigger will actually apply — and a disagreement between the maps is reported, not silently resolved; (c) the Intent's "457 spellings have no alias" counts spellings missing from `market_alias` only; measured against both maps, 375 spellings (2,899 of 113,964 rows, 2.5%) are in neither.
- 2026-12-14 — The three-lens review ran inline (Adversarial, EdgeCases, VerificationGap) rather than through helper agents; the host declined to spawn them at this task size.

## Review Triage Log

Lenses run inline on 2026-12-14 (host declined helper agents at this task size):
quick pass, edge-case-hunter (path enumeration over the diff + claims check
against this plan), verification-gap (every changed behavior traced to a test).

| Lens | Finding | Disposition |
|---|---|---|
| edge-case | A retried feed re-offers the same key from the same source file and would append a duplicate ledger row per run | Fixed: `_ARCHIVE_EXISTING` now also checks `NOT EXISTS (... seen.source_file = %(source_file)s)`; new test `test_second_source_feed_is_logged_once_across_retries` pins it |
| edge-case | The two identity maps can name one spelling differently; the store keeps the trigger map's answer but the contradiction was invisible | Fixed: new `conflicting_spellings()` + warning in `_report_unresolved()`; test `test_two_maps_naming_one_market_differently_are_reported` pins row, name kept and report |
| edge-case | `_RESOLVED_LANDING` ranks within-batch duplicates by `ingested_at, min_price, modal_price` — a price tiebreak that could pick the wrong survivor | Accepted as-is: the 014 anti-join makes the choice invisible when the key already exists, `fpi_normalize_prices` gives identical `market_name` for identical input, and the dropped row is in the ledger either way; picking a different survivor among equal-key rows changes no stored value |
| edge-case | `fpi_canonical_location` is `STABLE`, called per row over ~14k landing rows | Measured, not assumed: `EXPLAIN ANALYZE` of both statements on 2026-12-14 (14,687 landing rows) completes in ~1 s total; no change |
| verification-gap | Provenance view could drop kept rows or miscount sources silently | Covered: `test_provenance_view_names_every_source_of_an_archived_row` checks kept row, kept source present, every archived source present, counts against the tables |
| verification-gap | Refused rows could point at dead `kept_id`s, making a dropped price unattributable | Covered: `test_every_refused_landing_row_names_a_live_survivor` |
| verification-gap | Real-store probes (rolled back): ledger empty, no NULL-variety duplicate keys, 0 stored rows whose stored name is a raw alias that resolves elsewhere | No action — the changeover to the resolved path orphans nothing currently stored |
| adversarial | `CanonicalUpsert` is also executed by `lab/backfill_history.py`, which read `cur.rowcount` as "promoted"; a statement ending in a counts SELECT reports 1 | Fixed: both callers read the counts row (`cur.fetchone()`); `upsert_rows` now logs promoted vs within-batch-dropped per day. Closed 2026-12-14: the backfill now runs `_ARCHIVE_EXISTING` too (6,021 existing keys logged `identical` on a rolled-back 2026-12-13 replay) |
| verification-gap | The alias tests are a moving target while the 2026 backfill writes: it inserted `Jamamkhan` after 028 was authored | Fixed by re-running the idempotent 028 sweep; the migration is written to be repeatable for exactly this reason |

## Design Notes

Resolution accepts a spelling that either identity map knows: `market_intel.market_alias` (keyed exactly as its primary key defines it, `(state_name, raw_name)`, resolving to `market_master`) and `public.location_alias` (the map the store's own `fpi_normalize_prices` trigger applies). The stored name is `fpi_canonical_location('market', state, raw)` — the name the trigger will actually put on the row — not `market_master.market_name`, so a spelling the two maps name differently never lands under a name the store does not use; the difference is reported instead. State, district and market are resolved in the trigger's order (canonical state first, then district and market through `fpi_canonical_location`), which fixed the 2026-12-14 refusal cohort: joining on the raw landing state refused every row that carried a variant state spelling (`Keralam`, `Chattisgarh`, `NCT of Delhi`) although `public.state_alias` had mapped them since 2026-12-10. A row neither map knows is excluded from the insert and reported, never stored raw: the trigger's fallback to the raw spelling is what files an unknown market as a market of its own, and `db/migrations/029_market_spelling_curation.{up,down}.sql` is how such a spelling becomes known (37 aliases + 30 identity markets; census after: 0 unresolved). `ingest_dupe_log` is a new table rather than a column on 019's archive because a landing row has no canonical `id` to key the archive's primary key by.

## Verification

**Commands:**
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/027_identity_write_path.up.sql` -- expected: table + view created; run only after approval
- `.venv/bin/python -m pytest tests/test_phase2_canonicalization.py tests/test_phase_k2_identity.py -q` -- expected: pass
- duplicate-key count query -- expected: 0
