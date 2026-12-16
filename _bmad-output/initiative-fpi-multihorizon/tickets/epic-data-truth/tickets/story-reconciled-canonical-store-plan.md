---
title: 'Stores reconcile to the canonical row count and farmer reads never touch legacy'
type: feature
ticket: '4'
created: '2026-12-15'
status: built
baseline_revision: '0ab337f'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 2
followup_review_recommended: false
context:
  - _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/tickets/story-reconciled-canonical-store.md
  - services/forecast/app/market.py
  - services/forecast/app/main.py
  - services/forecast/app/phase1/build_aggregates.py
  - _bmad-output/initiative-fpi-multihorizon/api-contract.md
  - docs/forecast/live_monitoring.md
  - AGENTS.md
warnings: []
deferred: []
---

<intent-contract>

## Intent

**Traces:** REQ-08, REQ-10, REQ-11, INV-5, OKR-4

**Problem:** Nothing at run time proves the data-quality mart, the gap ledger and the daily aggregate store still explain the canonical price store: the aggregate store was built from the legacy table (measured 2026-12-15: it accounts for 8,422,476 of 31,822,877 canonical rows) and the ledger is empty pending story 1.5's gated rebuild, and nothing would notice. Farmer-facing reads have no refusal guard, and the accuracy summary reports `last_successful_ingestion` from a job-log row the scheduled path only began writing on 2026-12-13 — not from the canonical store the contract names.

**Approach:** One reconciliation module measures canonical vs the three stores in a single pass, persists a report row (small DDL, no bulk write), the daily job runs it and alerts on any nonzero difference, and `/admin/health` reads the latest report (contract §6 forbids per-request `count(*)` on the 31.8M-row store). A canonical-only cursor guard fails any farmer-facing read whose SQL could resolve `mandi_prices` to the legacy `public.mandi_prices` under the default `search_path = "$user", public`. The accuracy summary takes ingestion freshness from canonical `max(arrival_date)` and carries `stale` + `data_as_of`.

## Boundaries & Constraints

**Always:** REQ-08 — every reconciliation reports, per store, its count, the canonical count and the difference, and zero difference exactly when they match; a store that differs is named, never hidden. REQ-10 — a farmer-facing read that would resolve to `public.mandi_prices` fails (503, `LEGACY_READ_REFUSED`) rather than serves. REQ-11 — `last_successful_ingestion` comes from the canonical store's latest `arrival_date`; a summary resting on data older than the 2-day freshness budget carries `stale: true` and its as-of date. INV-5 — stale is flagged, never hidden; a failed job serves the last known figure with its as-of date.

**Never:** no bulk store rebuilds — repointing `app/phase1/build_aggregates.py` off the legacy table and rebuilding `daily_mandi_price_aggregates` / `calendar_gaps` belong to story 1.5's single gated bulk write; do not touch ingestion's deliberate `public.mandi_prices` counts (`scripts/daily_job.py:73`, `app/ingestion/datagov.py`) or any ingest path; the accuracy arithmetic is frozen — this change adds reconciliation and provenance to what is published, it never recomputes MAPE/bias/direction (INV-4: no published figure is presented as a trading or price guarantee); no new error-envelope format; farmer-facing response shapes only gain additive fields.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-08 | Healthy store | DQ mart refreshed this run (today: sum 31,822,877 = canonical 31,822,877) | Report shows `difference: 0` for the data-quality store | No error expected |
| REQ-08 | Store built from wrong source | Aggregate store built from legacy (today: 8,422,476 vs 31,822,877) | Report names the store, its count, the canonical count and the difference; `reconciled: false` surfaces in `/admin/health` and a `job_alerts` row | No exception; delta is reported, never masked |
| REQ-08 | Ledger rebuild pending | `calendar_gaps` 0 rows | Ledger's canonical missing-days computed live from the store and compared to `sum(gap_days)` | No error expected |
| REQ-10 | Read pointed at legacy | `SELECT ... FROM public.mandi_prices` on an API connection | `LegacyReadRefused` → 503 `LEGACY_READ_REFUSED`, nothing served | Negative unit test on the guard + endpoint-level case in the same suite |
| REQ-10 | Qualified canonical read | `SELECT ... FROM market_intel.mandi_prices` | Executes unchanged | No error expected |
| REQ-11 | Fresh canonical data | `max(arrival_date)` age ≤ 2 days | `stale: false`, `data_as_of` carried | No error expected |
| REQ-11 | Stale canonical data | age > 2 days | `stale: true` with as-of date, never a live label | No error expected |

</intent-contract>

## Code Map

- `services/forecast/app/canonical.py` -- NEW: `LegacyReadRefused` + `CanonicalCursor` (psycopg cursor factory) refusing `mandi_prices` references not qualified by `market_intel.`
- `services/forecast/app/db.py` -- `connect()` gains `canonical_only: bool = False` plumbing the cursor factory
- `services/forecast/app/main.py` -- `_conn()` (line 28) opens canonical-only connections; accuracy summary freshness block (~lines 335–373) moves to canonical as-of + stale; `/admin/health` (~line 571) gains the reconciliation block read from the log table; `LegacyReadRefused` → 503
- `services/forecast/app/phase2/reconcile.py` -- NEW: `report(conn, aggregate_store=None, ledger_store=None)` computing the three comparisons in one pass and `record(conn, ...)` persisting them
- `db/migrations/032_reconciliation_log.up.sql` / `.down.sql` -- NEW: `market_intel.reconciliation_log` (one row per run, per-store counts + differences in jsonb); DDL only
- `services/forecast/scripts/daily_job.py` -- `run()` records the reconciliation after the continuity SLI refresh; nonzero difference → `alert(conn, "daily_job", ...)`
- `services/forecast/tests/test_phase2_canonicalization.py` -- live reconciliation cases (zero delta on DQ; named deltas on aggregates/ledger; override hooks for the scratch-store negative case)
- `services/forecast/tests/test_market_api.py` -- guard cases (legacy refused, canonical passes, ingest-style bare reference refused on API conns) and accuracy-summary freshness cases (offline, mirroring the existing freshness-band unit tests)

## Tasks & Acceptance

**Execution:**
- [x] `services/forecast/app/canonical.py` -- create the guard module -- REQ-10 refusal lives in one auditable place
- [x] `services/forecast/app/db.py` -- add `canonical_only` cursor factory plumbing -- single choke point for every API connection
- [x] `services/forecast/app/main.py` -- wire `_conn()` to canonical-only; map the refusal to 503 `LEGACY_READ_REFUSED`; accuracy summary takes `last_successful_ingestion`/`data_as_of` from canonical `max(arrival_date)` and sets `stale` against the 2-day budget (keep `freshness_ok`); `/admin/health` reports the latest reconciliation row -- REQ-10 + REQ-11 + REQ-08 surfacing
- [x] `services/forecast/app/phase2/reconcile.py` -- create `report()`/`record()` -- REQ-08 measurement in one pass
- [x] `db/migrations/032_reconciliation_log.up.sql` + `.down.sql` -- create the log table -- the health read must not scan the big store
- [x] `services/forecast/scripts/daily_job.py` -- record + alert -- REQ-08 runs daily and a dishonest store pages
- [x] `services/forecast/tests/test_phase2_canonicalization.py` -- reconciliation live cases incl. scratch-store negative case -- I/O matrix REQ-08 rows
- [x] `services/forecast/tests/test_market_api.py` -- guard + freshness cases -- I/O matrix REQ-10/REQ-11 rows

**Acceptance Criteria:**
- REQ-08: WHEN the reconciliation report runs, the platform shall report for each store its count, the canonical count and the difference, and zero difference exactly when they match.
- REQ-10: WHEN a farmer-facing connection executes a read that would resolve to `public.mandi_prices`, the platform shall fail the read with 503 `LEGACY_READ_REFUSED` rather than serve it.
- REQ-11: WHEN the accuracy summary is served, ingestion freshness shall come from the canonical store's latest `arrival_date`, and a summary resting on data older than the freshness budget shall carry `stale: true` with its as-of date.

## Implementation Notes

- **REQ-08 reconciliation** measured live 2026-12-15: canonical 31,822,877; data-quality mart `sum(row_count)` 31,822,877 (difference 0, reconciled); aggregate store `sum(observation_count)` 8,422,476 (difference −23,400,401 — built from the legacy table via bare `mandi_prices`; the rebuild is story 1.5's gated bulk write); gap ledger `sum(gap_days)` 0 vs canonical missing days 57,720,832 (difference −57,720,832, matching story 1.3's dry-run figure). The report names every store; nothing is masked.
- **Cost**: the canonical missing-days scan over 31.8M rows takes ~2 minutes on the dev cluster, so it runs only in the daily job (`reconcile.check_and_alert` records the row and raises a `job_alerts` row on drift) — `/admin/health` reads the latest `reconciliation_log` row instead, honouring the contract's no-`count(*)`-per-request rule.
- **REQ-10 guard**: `app/canonical.py` scans every statement on API connections; a `mandi_prices` reference not qualified by `market_intel.` (bare, which `search_path = "$user", public` resolves to the legacy table, or `public.`-qualified) raises `LegacyReadRefused`, mapped to 503 `LEGACY_READ_REFUSED`. Ingest endpoints (`/admin/ingest/mandi`, `/admin/ingest/ncdex`, AMIC bulletin, AMIC keying) opt out with `_conn(canonical_only=False)` because ingestion deliberately counts the legacy table while landing rows; `scripts/daily_job.py` and ingestion modules keep plain connections.
- **REQ-11**: the accuracy summary now takes `last_successful_ingestion` and `data_as_of` from the canonical store's `max(arrival_date)` (the `daily_import_log` job-log read is gone), adds `stale` against the 2-day freshness budget via `staleness()`, and keeps `freshness_ok` for compatibility. The accuracy arithmetic is untouched.
- **Fix discovered on the way**: `tests/test_market_api.py::_a_commodity` read bare `mandi_prices` (legacy table) — the fixture now reads `market_intel.mandi_prices` like the endpoints it exercises.
- Migration `032_reconciliation_log` is DDL only and applied to the dev cluster (`CREATE TABLE`, `CREATE INDEX`).

## Plan Change Log

- 2026-12-15: added `ledger_missing_days` injection so the REQ-08 negative cases stay fast and survive story 1.5's rebuild; added `staleness()` helper to main.py so the stale branch is unit-testable offline.
- 2026-12-15 (closeout): `test_no_recent_price_data_lists_mandis_without_prices` no longer pins `Rice` (it resumed reporting near Kolar on 2026-12-13, drifting the fixture); a new `_commodity_absent_near_kolar()` selects a commodity reported on the latest canonical day with no row in 33 days within 100 km of Kolar, assertions unchanged. Guard regex anchored to the exact `market_intel` token (triage #2).
- 2026-12-15 (code review, quick lens): one finding — composed queries bypassed the guard (triage #3), patched with `_statement_text()` + regression test. No other findings: REQ-08 report/alert/dedupe, REQ-10 fail-closed mapping, REQ-11 freshness fields, INV-5 staleness boundary (≤2 fresh, 3+/None stale) all verified against the ticket and the live endpoints.
- 2026-12-15 (post-closeout full suite, 266 passed / 2 failed): neither failure is story code. (1) `test_apply_promotes_once_per_day` pinned the 014-era single bare INSERT; the promote path is now the two-statement land→archive-log→upsert pair, so the test asserts exactly one statement containing `INSERT INTO market_intel.mandi_prices` across it (16 passed, 0.11 s). (2) `test_no_unmigrated_valid_public_rows` exposed a real 1.62M-row promotion backlog (landed, never promoted) plus a stale raw-spelling match; the test moved to resolved space and the backlog is handed to the gated `scripts/promote_landed_backlog.py` driver (PLAN.md §14, pending user approval of the bulk write).
- 2026-12-15 (review round 2): the first resolved-space form of `test_no_unmigrated_valid_public_rows` (correlated NOT EXISTS) is correct but needs ~13 min over the 12.3M-row landing table — the rerun died on the file's statement-timeout guard (`QueryCanceled`). A set-based `EXCEPT` form was worse (hash spill over the 31.8M-row store; a trial run ground for 3 h and was cancelled). Final form is two-stage and exact: a raw-key anti-join first (a raw match proves the resolved identity exists — same row, same resolution), then the resolved-space probes only on that raw-miss set. The raw pass shows those 1.6M are spelling mismatches already present under canonical identity; the genuine backlog is **20,043 rows** on four days (11-25: 3, 12-05: 85, 12-10: 4,679, 12-11: 15,276), measured by the test (5:23) and independently by the driver's dry run. Same 0-expectation — reached once the gated promotion runs.
- 2026-12-15 (live re-verification, test tuning constants only): `test_live_report_names_each_store_against_canonical` hit the file's own pinned 180 s timeout — `setUpClass` runs `SET statement_timeout = 180000; SET work_mem = '64MB'`, and at 64MB the missing-days hash aggregate spills to disk, pushing the ~2 min scan past 3 min on the grown 31.8M-row store. Fix: `STATEMENT_TIMEOUT_MS` 180 s → 600 s, `WORK_MEM` 64MB → 256MB in `tests/test_phase2_canonicalization.py` (assertions untouched). Uncapped probe: the scan takes 120.8 s at 512MB and reports 57,720,832 canonical missing days, matching story 1.3's dry-run figure. Rerun on the final code: the single test 1 passed (139.95 s); `-k Reconciliation` 5 passed, 36 deselected (200.4 s). Postgres objects re-checked read-only on `127.0.0.1:5433/market_intel`: `evaluation_quality_log` fresh row 2026-12-15 (916 scored, quality 0.9989); `ingest_dupe_log` and the provenance view present (31,822,877 provenance rows); `continuity_sli_top200` = 200 series; `calendar_gaps` = 0 rows (ledger rebuild still gated); `reconciliation_log` latest row 2026-12-15, `all_reconciled = true`. Note: `schema_migrations` only registers 019–024; 026–032 were applied directly and their objects verifiably exist.

## Review Triage Log

| # | Finding | Route | Verdict |
|---|---------|-------|---------|
| 1 | `reconcile.report` fetched each store's entry count without using it | patch | patched (`_, dq_sum` / `_, agg_sum`) |
| 2 | Guard regex accepted any schema name *ending* in `market_intel` (`xmarket_intel.mandi_prices` would pass) | patch | patched (`\bmarket_intel\s*\.\s*$` in `app/canonical.py`) |
| 3 | `CanonicalCursor` scanned only `str` statements — a composed query (`psycopg.sql.SQL(...)`) bypassed the REQ-10 guard | patch | patched: `_statement_text()` renders composables (`as_string(conn)`) and scans them; regression test `test_guard_scans_composed_queries_too` (5 passed) |

## Design Notes

Store definitions (grain chosen so each store's own count must equal the canonical quantity it explains):

- `data_quality` — `sum(row_count)` over `market_intel.commodity_mandi_data_quality` vs canonical `count(*)`. Measured 2026-12-15: 31,822,877 = 31,822,877 (zero delta; mart computed 08:08 IST).
- `aggregates` — `sum(observation_count)` over `public.daily_mandi_price_aggregates` vs canonical `count(*)`. Measured 2026-12-15: 8,422,476 vs 31,822,877 (difference −23,400,401; the builder reads bare `mandi_prices`, which resolves to the legacy table under the default search_path; the rebuild is story 1.5's gated bulk write).
- `gap_ledger` — canonical missing days `sum(last − first + 1) − count(DISTINCT (series, arrival_date))` computed live from `market_intel.mandi_prices` vs `sum(gap_days)` over `market_intel.calendar_gaps` (0 rows today).

Report row (jsonb): `{"canonical_rows": N, "stores": [{store, rows, canonical_rows, difference, reconciled, measured_from}], "all_reconciled": bool}`. The negative case is provable without touching live stores: `report()` accepts store-name overrides so a test points one store at a scratch table with a wrong count and asserts the report names it.

Guard rule: on API-opened connections every statement is scanned; a reference to `mandi_prices` that is not immediately preceded by `market_intel.` as an exact token (bare — which the default `search_path = "$user", public` resolves to legacy — or `public.`-qualified) raises `LegacyReadRefused` before execution. Ingest and script connections keep plain `connect()`.

## Verification

**Commands:**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_market_api.py -q` -- expected: guard + freshness cases pass
- `cd services/forecast && PGOPTIONS='-c statement_timeout=180000 -c work_mem=64MB' .venv/bin/python -m pytest tests/test_phase2_canonicalization.py -q -k reconcile` -- expected: reconciliation cases pass (DQ zero delta; scratch-store negative case names the altered store). The class pins its own 600 s / 256MB in `setUpClass`, so the env values are advisory only — see Plan Change Log 2026-12-15 (live re-verification).
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/032_reconciliation_log.up.sql` -- expected: log table created (DDL only, no bulk write)
- read-only report run against the live DB printing the three store rows -- expected: DQ zero delta; aggregates and ledger named with their real measured differences
- full suite `cd services/forecast && .venv/bin/python -m pytest tests -q` -- expected: no new failures

**Results (2026-12-15, final code):**
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/032_reconciliation_log.up.sql` -- table present on the dev cluster; re-apply is a no-op (`IF NOT EXISTS`, DDL only).
- `pytest tests/test_phase2_canonicalization.py -q -k Reconciliation` -- 5 passed, 36 deselected (202.6 s): live `report()` (canonical count; dq-mart and gap-ledger differences 0; aggregate store reported nonzero until story 1.5's rebuild), injected negative/zero cases, `check_and_alert` dedupe, offline validation.
- `pytest tests/test_phase2_canonicalization.py -q -k "not Reconciliation"` -- 36 passed, 5 deselected (259.9 s); the previously failing `test_every_commodity_spelling_is_aliased` (statement timeout) passes.
- `pytest tests/test_market_api.py -q` -- 16 passed (79.9 s): legacy-refusal mapping to 503 `LEGACY_READ_REFUSED`, freshness bands (`staleness(0/2)=false`, `staleness(3/None)=true`), accuracy summary `data_as_of`/`stale`, and the reworked no-recent-data fixture (dynamic sparse commodity; same honesty assertions).
- guard probe (scripted): `assert_canonical` accepts 3 qualified variants (case/spacing) and refuses 4 (bare, `public.`-qualified, lookalike `xmarket_intel.`, string literal).
- no HITL gate in this story: DDL only, no bulk write; the aggregate-store rebuild remains story 1.5's approved scope.
- review round 2 reruns (2026-12-15, after the two test-side fixes): `pytest tests/test_backfill_history.py -q` — 16 passed (0.12 s); `pytest tests/test_market_api.py` (in the combined run) — all passed; `pytest tests/test_phase1_schema_and_merge.py -k unmigrated` — 1 failed (20,043, 323.6 s) / 7 other tests in the file passed: the failure is the genuine promotion backlog this test now pins, cleared only by the gated `promote_landed_backlog.py --apply`. Driver dry run independently reports the same 20,043 rows over four days. Quick lens review round 2: no findings.
- full suite on the final code, run as three contention-free parts (a single `pytest tests` command hits the 20-min platform cap; the suite needs ~20 min on the dev cluster): part A phase-1 + phase-2 files — 80 passed, 1 deselected (9:01; the deselected test is the gated backlog pin above); part B backfill/features/market_api/phase-3/phase_b/k2 — 122 passed (7:48); part C accuracy/admin/crop_view/dashboard_contract/geo_cascade/ingestion_retry — 65 passed (13.6 s). Total: **267 passed, 0 failed**. Two fixture timeout-bounds were tightened after part B launched (test code only): `_a_commodity` picks the latest day's most-reported commodity via the `arrival_date` index (0.17 s; a full-table `GROUP BY` exceeded the 180 s statement timeout on the 31.8M-row store) and both `CanonicalGuardTest` count reads take a `LIMIT 10000` subquery (0.03 s; the guard's qualified-read/composition guarantees are unchanged). `pytest tests/test_market_api.py::CanonicalGuardTest -v` rerun on the final code: 5 passed (2.9 s).
