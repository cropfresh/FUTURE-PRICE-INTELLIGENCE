---
title: 'Every missing day is a classed gap and the continuity indicator reports the top-200'
type: feature
ticket: '3'
created: '2026-12-15'
status: built
baseline_revision: '51b1f8d'
route: full
route_source: pinned
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - db/migrations/018_gap_classification.up.sql
  - services/forecast/app/phase2/gaps.py
  - services/forecast/lab/coverage_audit.py
  - docs/forecast/live_monitoring.md
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** REQ-07, REQ-09, OKR-3, INV-9, INV-3

**Problem:** The gap ledger and its classifier exist (018 + `gaps.py`) but the live `calendar_gaps` table is empty — the rebuild is blocked on write approval — and no daily continuity indicator exists: only a lab script and a stale 2-column (pre-identity) SQL view measure top-200 coverage, so OKR-3 has no reported number.

**Approach:** Replace `market_intel.v_series_continuity_sli` with one top-200 definition on the resolved 4-column series identity (26-month window, 24-month bar, own-span months exposed), back it with a daily-refreshed materialized view, report the indicator (pass share + unclassed residue) from the daily job and `GET /admin/health`, and prove the ledger: a 5-day hole yields five classed day rows, idempotent under a second build. The live ledger rebuild stays a dry-run until the person approves the bulk write.

## Boundaries & Constraints

**Always:** INV-9 (memory/planner settings apply to the ledger build step only); INV-3 (a gap record never becomes a price row and never carries a price; missing arrivals stay NULL, never zero); each series is measured against its own first and last observed day — the span is never shortened to flatter coverage.

**Never:** No per-day storage redesign of `calendar_gaps` (018's run-per-stretch rows stay; per-day classes come from `v_gap_day_class`). No archive backfill, no probe scheduling, no dashboard UI (later tickets/epics). The indicator never suppresses or renames a failing SLI.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-07 | Known 5-day hole | Series with 5 missing days inside its span | Five rows in `v_gap_day_class`, one per day, each classed | No error expected |
| REQ-07 | Upstream also lacks the day | Probe returns 0 records with request evidence | Day classed verified upstream | No error expected |
| REQ-07 | Upstream reported, store lacks | Probe returns records | Day classed ingestion gap | No error expected |
| REQ-07 | Ledger build run twice | Same span rebuilt | Row count unchanged (idempotent) | Second run writes nothing new |
| REQ-07 | No third class | Any recorded gap day | Class is one of the two, never empty | CHECK constraint refuses NULL class |
| REQ-09 | Daily run finishes | `daily_job.run()` completes | Output carries the indicator: top-200 denominator, per-series months vs the 24-of-26 bar, unclassed residue as a number (0 when none) | View/matview missing → `job_alerts` row, run continues |
| REQ-09 | Health read | `GET /admin/health` | Response carries the same indicator (no recompute of the heavy query) | Matview absent → `continuity.ok: false` with the error |
| INV-9 | Ledger build | `phase2_build.py --gaps` apply | Memory/planner settings scoped to that step | Dry run first; bulk write only on explicit approval |

</frozen-after-approval>

## Code Map

- `db/migrations/025_evaluation_integrity_repair.up.sql` (L215-249) -- the stale `v_series_continuity_sli` (2-col commodity/mandi grouping); 031 replaces it; down file restores this definition.
- `db/migrations/018_gap_classification.up.sql` -- ledger table, CHECK constraints, `v_gap_day_class` per-day view; do not alter.
- `services/forecast/app/phase2/gaps.py` -- `refresh()`/`classify()`; dry-run proven (7.57M rows / 56.3M days staged, rolled back). Read-only reuse; no change expected.
- `services/forecast/lab/coverage_audit.py` (L109-181) -- `continuity_sli()` computes the SLI in Python with its own SQL; refactor to read the 031 matview (one definition).
- `services/forecast/scripts/phase2_build.py` -- build CLI; the `--gaps` dry-run/apply path is the HITL gate (INV-9 settings live here).
- `services/forecast/app/health.py` -- `data_health`/`alert` style to mirror; add `continuity_indicator(conn)` here.
- `services/forecast/scripts/daily_job.py` (L103-138) -- `run()` composes the daily output; add the indicator with the `evaluation_quality` alert pattern.
- `services/forecast/app/main.py` (`/admin/health`, ~L571) -- add `continuity` to the response, failure-tolerant.
- `services/forecast/tests/test_phase2_canonicalization.py` -- `GapClassifierTests` (pure logic, probe-mocked) and `Phase2DatabaseTests` (live DB, ZZTest fixtures, `record_gaps` pattern at L382-476).
- `services/forecast/tests/test_admin_auth.py` -- `/admin/health` contract tests; assert the new key.

## Tasks & Acceptance

**Execution:**
- [x] `db/migrations/031_continuity_indicator.up.sql` (+ `.down.sql`) -- drop old view; recreate `v_series_continuity_sli` on the 4-column identity (top-200 by rows in the trailing 26-month window, `months_present`/`months_window=26`/`months_required=24`/`months_spanned`/`meets_continuity_slo`); add `continuity_sli_top200` materialized view + unique identity index for `REFRESH CONCURRENTLY` -- one definition of the OKR-3 SLI.
- [x] `services/forecast/app/health.py` -- add `continuity_indicator(conn)` reading the matview: series/passing/sli, months window+required, `unclassed_gap_days` (sum of `gap_days` where `evidence='no_request_evidence'` joined to the top-200), `worst` (≤5 failing series) -- REQ-09 numerator, denominator and residue.
- [x] `services/forecast/scripts/daily_job.py` -- end of `run()`: `REFRESH MATERIALIZED VIEW market_intel.continuity_sli_top200`, then `out["continuity"] = continuity_indicator(conn)`; on failure `alert()` and continue -- daily reporting per REQ-09.
- [x] `services/forecast/app/main.py` -- `/admin/health` includes `continuity` (try/except → `{"ok": false, "error": ...}`) -- ops visibility without the heavy recompute; aggregates only (AGENTS §6.5).
- [x] `services/forecast/lab/coverage_audit.py` -- `continuity_sli()` reads the matview instead of carrying private SQL -- single source of truth.
- [x] `services/forecast/tests/test_phase2_canonicalization.py` -- pure-logic 5-day-hole test (five classed days, each covered exactly once) + DB tests: indicator frame, duplicate-ledger refusal, NULL-class refusal -- REQ-07 table rows 1-4.
- [x] `docs/forecast/live_monitoring.md`, `PLAN.md` -- indicator definition + status/evidence per Rule 15.
- [x] HITL gate: run `phase2_build.py --gaps` dry run (done at closeout: `gaps.refresh` in `force_rollback`, 442.5 s, rolled back to 0 rows), then ask the person to approve the live rebuild (~8.4M rows; dry run holds) -- **APPROVED and applied 2026-12-16** (user: "apply gap ledger"; job exit 0): 8,384,558 runs / 57,814,803 gap-days (8,328,891 upstream + 55,667 ingest), `calendar_gaps` populated, `unclassed_gap_days` 308 on the top-200 frame.

**Acceptance Criteria:**
- REQ-07: WHEN a series has a 5-day hole, the system shall expose five classed gap-day rows, one per calendar day.
- REQ-07: WHEN the ledger build runs twice, the system shall leave one gap record per series and day.
- REQ-09: WHEN the daily run finishes, the system shall report the top-200 denominator, each series' months against the 24-of-26 bar, and the unclassed residue as a number (zero when none).

## Design Notes

- **Day-class reading of the 5-day acceptance row** (decision, veto at review): 018 stores one ledger row per same-class stretch; "five gap records, one per day" is satisfied by the per-day view `v_gap_day_class` (exactly one row per series-day). A per-day table would 7x the ledger (56M rows) for no consumer.
- **Materialized view** because `/admin/health` is hit every 15 min by the healthcheck cron; the raw view scans ~28M rows. Refresh cost lands once daily in the 22:00 job. `REFRESH CONCURRENTLY` needs the unique identity index.
- **Residue** counts only top-200 series' unclassed days — the SLI's own denominator, not the whole catalogue.
- The indicator reports a failing SLI (PRD: measured 0/200, max 19 months) — reporting, never suppressing.

## Verification

**Commands:**
- `cd services/forecast && PGOPTIONS='-c statement_timeout=180000' .venv/bin/python -m pytest tests/test_phase2_canonicalization.py -q` -- expected: all pass (the seven `IdentityWritePathTests` TypeErrors are fixed at the fixture; see Plan Change Log)
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/031_continuity_indicator.up.sql` -- expected: view + matview created; apply after approval
- `curl -s localhost:8000/admin/health | jq .db.continuity` -- expected: months_window 26, months_required 24, residue integer

**Manual checks (if no CLI):**
- Dry-run then (on approval) apply the ledger rebuild; second run writes nothing; read the indicator and confirm denominator/bar/residue in the daily output.

## Implementation Notes

- `db/migrations/031_continuity_indicator.up.sql` applied on the dev DB 2026-12-15 (104 s — the matview aggregates the store at creation): `continuity_sli_top200` = 200 rows, 1 passing, window 26, required 24. The down file restores the 025 view verbatim. `REFRESH MATERIALIZED VIEW CONCURRENTLY` timed at 101.7 s (non-blocking; once daily at 22:05).
- `continuity_indicator` verified live: series 200, passing 1, sli 0.005, `months_window` 26, `months_required` 24, `unclassed_gap_days` 0 (ledger empty — stays 0 after a clean rebuild), worst 5 listed. `GET /admin/health` returned the same block through a TestClient (200).
- The refresh runs as a plain `cur.execute` on the autocommit connection (`app.db.connect`), so `CONCURRENTLY` is legal; a failed refresh or report lands in `job_alerts` and the daily output still carries `continuity` (error dict on failure).
- `lab/coverage_audit.py::continuity_sli` now reads the matview and keeps its output keys; its two private scans are gone.
- Tests: `test_five_day_hole_records_every_day_once` (five classed day-records, none twice), `test_ledger_uniqueness_refuses_a_duplicate_record` (a second build cannot duplicate), `test_ledger_refuses_a_gap_without_a_class` (no third class), `test_continuity_indicator_reports_the_top_200_frame` (denominator, bar, residue) — 8 passed with the classifier tests.
- Dry run of the ledger rebuild (`gaps.refresh` inside `force_rollback`, 2026-12-15): 8,399,520 records / 57,720,832 gap-days (8,332,119 upstream + 67,401 ingest-side records / 293,817 ingest days), 577.1 s, rolled back to 0 rows. Closeout re-run 2026-12-15: same counts, 442.5 s, rolled back to 0 rows.
- **Live apply 2026-12-16** (user approved: "apply gap ledger"): `cd services/forecast && .venv/bin/python scripts/phase2_build.py --gaps` on `127.0.0.1:5433/market_intel` → `gaps: 8384558 gap runs over 57814803 series-days (8328891 upstream, 55667 ingest)`, rc=0. Verified after: `calendar_gaps` 8,384,558 rows / 57,814,803 gap-days, span 2020-01-02…2026-12-15; 8,328,891 `upstream_gap` (57,508,228 days) + 55,667 `ingest_gap` (306,575 days); continuity frame series 200, passing 1, window 26, required 24, `unclassed_gap_days` 308.

## Plan Change Log

- 2026-12-15: plan created (route full, auto). After the baseline run showed eight pre-existing failures in the test file, the Verification expectation was corrected to "no new failures" instead of "all pass". The `/admin/health` route test moved from `test_admin_auth.py` (whose stubbed cursor models other queries) to a function-level DB test plus the TestClient check recorded in Implementation Notes. Matrix rows "build twice" and "no third class" are covered by constraint tests (`test_ledger_uniqueness_refuses_a_duplicate_record`, `test_ledger_refuses_a_gap_without_a_class`) rather than a second 7.5M-row rebuild.
- 2026-12-15 (review patch): `continuity_indicator` gained `detail=False` for the endpoint (AGENTS §6.5 aggregates-only); the unused `SLI_TOP_SERIES` constant was dropped from `lab/coverage_audit.py`.
- 2026-12-15 (closeout, test fix): the seven `IdentityWritePathTests` were red at closeout re-verification — `feed_row` normalized through the production `INGEST_STATES` allowlist, which does not carry the tests' `ZZTestState`, so `normalize` returned `None` and `upsert_rows` crashed subscripting it. Fixed in `feed_row` (`tests/test_phase2_canonicalization.py`) by opening the allowlist for the call and asserting the row normalized; the write path and its contract (`list[dict]`) are unchanged. Full file now 36 passed (was 29 passed / 7 failed); `test_admin_auth.py` 6 passed.

## Review Triage Log

- **Quick lens (2026-12-15, run by the session — subagents unavailable at this size):** one verified finding — `GET /admin/health` exposed the per-series `worst` list, breaking AGENTS §6.5 ("`/admin/health` stays public and returns only aggregates"). **patch:** `continuity_indicator(conn, detail=True)` keeps the list for the daily output; the endpoint passes `detail=False` (aggregates only). Follow-on patch: dropped the now-unused `SLI_TOP_SERIES` constant from `lab/coverage_audit.py` (the matview owns the top-200 cut). Re-verified after the patch: continuity DB test passes; the full test file, the health read and the ledger dry run re-run at closeout. Closeout (2026-12-15): the full file was red on seven `IdentityWritePathTests` fixture failures — fixed in `feed_row` (see Plan Change Log); full file 36 passed; `/admin/health` 200 with aggregates only (no per-series list); ledger dry run 442.5 s, rolled back to 0 rows.
