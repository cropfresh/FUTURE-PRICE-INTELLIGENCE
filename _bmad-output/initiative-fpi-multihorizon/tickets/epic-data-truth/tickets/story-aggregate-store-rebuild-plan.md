---
title: 'The aggregate store and gap ledger rebuild from the canonical price store in one gated write'
type: feature
ticket: '5'
created: '2026-12-16'
status: built
baseline_revision: '7d2904d'
route: full
route_source: pinned
review: thorough
review_loop_iteration: 0
followup_review_recommended: false
context:
  - services/forecast/app/phase1/build_aggregates.py
  - services/forecast/app/phase1/build_masters.py
  - services/forecast/app/phase1/dq.py
  - services/forecast/app/phase2/gaps.py
  - services/forecast/app/phase2/reconcile.py
  - services/forecast/scripts/rebuild_aggregates.py
  - services/forecast/tests/test_phase1_aggregates.py
  - services/forecast/tests/test_features.py
warnings: []
deferred: []
---

# The aggregate store and gap ledger rebuild from the canonical price store in one gated write

## Intent

**Traces:** REQ-07, REQ-08, OKR-4; invariants INV-1 (canonical business key), INV-9 (analytical scope settings apply to the step only).

**Problem:** `public.daily_mandi_price_aggregates` is still built by `app/phase1/build_aggregates.py` from the legacy table `public.mandi_prices` (bare `mandi_prices`, legacy columns `commodity/state/district/mandi`): store sum(observation_count) 8,422,426 vs canonical 31,867,528 (2026-12-16). The store must be rebuilt from `market_intel.mandi_prices` so `reconcile.report()` shows `difference: 0` for the aggregate store (REQ-08) and the ledger classing stays canonical (REQ-07; ledger already rebuilt 2026-12-16).

**Approach:** Repoint the Phase 1 builders (`build_aggregates.py`, `build_masters.py`, `dq.py`) from bare legacy `mandi_prices` to qualified `market_intel.mandi_prices` with the canonical column names (`commodity_name`, `state_name`, `district_name`, `market_name`), keeping their joins, formulas and outputs unchanged. Add one gated rebuild script `scripts/rebuild_aggregates.py` (dry-run by default, `--apply` writes) that in ONE transaction: `SET LOCAL work_mem` (transaction-scoped, INV-9) → rebuild masters from canonical (additive upserts; required because 565,469 canonical rows / 13,585 series have no current `public.mandi_master` row, 990 series lack district match, 3 commodity spellings `Akarkara`/`Bichchu Phal`/`Heena` have no alias/master row, `Mizoram` missing from state_master) → full `dq.run(conn)` from canonical (fills `t_outlier_days` and `commodity_mandi_data_quality` for every pair) → full `build_aggregates.run(conn)` (TRUNCATE + INSERT from canonical) → verify `sum(observation_count) = count(market_intel.mandi_prices)` (raise → rollback, old store intact) → commit → `ANALYZE`. The gap ledger rebuild is already canonical (2026-12-16, 8,384,558 runs) and `gaps.refresh()` reads canonical; the script verifies the ledger via `reconcile` rather than rewriting it. `--apply` is never run without the user's written approval (hitl).

**Boundaries & Constraints:**

**Always:**
- Every builder read is from `market_intel.mandi_prices` (qualified); no builder reads `public.mandi_prices` after this change.
- Canonical rows are never dropped or coerced: the rebuild aborts and rolls back if any canonical row fails the master joins or if `sum(observation_count)` differs from the canonical count.
- The rebuild write runs in one transaction with `SET LOCAL` memory/planner settings (INV-9), dry-run by default, `--apply` as the only write path.
- `reconcile.report()` reports the aggregate store honestly; no code changes to `reconcile.py` or `gaps.py`.

**Never:**
- No change to price data, ingest paths, accuracy arithmetic, feature building (`features/build.py`), or the gap ledger rows.
- No edits to the uncommitted ticket 2.3 work in `features/build.py`, `features/spec.py`, `tests/test_features.py` beyond the fixture SQL lines this story needs, `PLAN.md` beyond the 1.5 status entry, or migration 036.
- No commit or push (the user commits).
- No schema DDL.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-08 | Rebuild applied | `--apply` on canonical store (2026-12-16: 31,867,528 rows) | One transaction rebuilds masters, dq mart and aggregate store from canonical; `reconcile.report()` aggregate store `difference: 0` (`sum(observation_count)` = canonical count) | Mismatch raises and rolls back; old store intact |
| REQ-08 | Dry run default | `rebuild_aggregates.py` with no flag | Prints JSON counts (canonical count, store rows, store sum, difference), writes nothing | Non-`market_intel` DB or missing canonical table → exit non-zero before any query that writes |
| REQ-07 | Ledger already canonical | `calendar_gaps` 8,384,558 runs from 2026-12-16 | No ledger rewrite; reconcile ledger store reports its canonical difference | Nonzero difference is reported, never hidden |
| INV-1 | Canonical business key | Canonical rows unique per 7-column key; no NULL state/market/commodity/date (verified 2026-12-16) | Every canonical row counted exactly once: `sum(observation_count)` = `count(*)` | Duplicate/join miss → post-check fails → rollback |
| INV-9 | Settings step-only | Rebuild runs with `SET LOCAL work_mem` inside the transaction | After commit the connection's `work_mem` is back to its prior value; no session-wide SET | n/a |
| REQ-08 | Scoped builder call | `build_aggregates.run(conn, commodity='ZZPhase1Crop')` | Deletes/rebuilds only that commodity's rows from canonical | Missing master/alias → no rows (existing scoped semantics) |

## Code Map

- `services/forecast/app/phase1/build_aggregates.py` — repoint SQL: `FROM mandi_prices mp` → `FROM market_intel.mandi_prices mp`; `mp.commodity/state/district/mandi` → `mp.commodity_name/state_name/district_name/market_name`; keep joins, formulas, columns; keep LEFT JOIN to `public.commodity_mandi_data_quality` qualified.
- `services/forecast/app/phase1/build_masters.py` — same repoint for `build_state_master`, `build_district_master`, `build_commodity_master`, `build_mandi_master`, `is_active`/geo updates (`mp.state/commodity/mandi/district`, `FROM mandi_prices`).
- `services/forecast/app/phase1/dq.py` — same repoint for `refresh_outlier_flags`, `_PAIR_STATS_SQL`, unit-mismatch and `max(arrival_date)` SQL.
- `services/forecast/scripts/rebuild_aggregates.py` (new) — gated CLI: dry-run default, `--apply`, `--work-mem`; preflight (database is `market_intel`, canonical table present); single transaction masters → dq → aggregates with `SET LOCAL work_mem`; coverage pre-check and post-check; JSON output.
- `services/forecast/tests/test_phase1_aggregates.py` — fixture rows seeded into `market_intel.mandi_prices` with canonical column names; teardown deletes canonical ZZ rows; assertions unchanged. Add tests for the rebuild script's dry-run (no writes), settings scope (INV-9), and post-check rollback on mismatch.
- `services/forecast/tests/test_features.py` — fixture SQL (`_insert_fixtures`, cleanup, reprice test) moved from `public.mandi_prices` legacy columns to `market_intel.mandi_prices` canonical columns; other uncommitted lines in this file untouched.
- `services/forecast/app/phase2/reconcile.py` — read only (no change): its aggregate store definition measures `sum(observation_count)` vs canonical count.
- `services/forecast/app/phase2/gaps.py` — read only (no change): already reads `market_intel.mandi_prices`.
- `PLAN.md` — add the 1.5 status entry with evidence.

## Tasks & Acceptance

### Execution

- [x] Repoint `build_aggregates.py` SQL to `market_intel.mandi_prices` canonical columns.
- [x] Repoint `build_masters.py` and `dq.py` SQL to `market_intel.mandi_prices` canonical columns.
- [x] Add `scripts/rebuild_aggregates.py` (dry-run default, `--apply`, one transaction, `SET LOCAL work_mem`, pre/post checks, rollback on mismatch).
- [x] Update `tests/test_phase1_aggregates.py` fixtures to canonical rows; add dry-run/settings-scope/rollback tests.
- [x] Update `tests/test_features.py` price fixture SQL to canonical rows (fixture lines only).
- [x] Run the phase1 aggregate tests and the rebuild dry-run against the live dev DB; record counts.
- [x] Update `PLAN.md` status entry for story 1.5.

### Acceptance Criteria

- [x] `build_aggregates.py`, `build_masters.py`, `dq.py` contain no bare `mandi_prices` read and no legacy column names (`mp.commodity`, `mp.state`, `mp.mandi`, `mp.district`).
- [x] `tests/test_phase1_aggregates.py` passes on the live dev DB after the fixture move.
- [x] Dry-run prints canonical count and store sum without writing; `--apply` is the only write path.
- [x] Rebuild dry-run on the live DB shows the current difference and the mapping gaps it would close; `--apply` remains un-run pending explicit user approval.
- [ ] After the user-approved `--apply` (later), `reconcile.report()` reports aggregate store `difference: 0`.

## Implementation Notes

- The public master tables are keyed by `fpi_norm` of names; rebuilding them from canonical guarantees join coverage (same source, same norm functions), which is why the gated transaction rebuilds masters before the aggregate store.
- `dq.run(conn)` full is included so `t_outlier_days` and `commodity_mandi_data_quality` are canonical-based for every pair, including the 3 new commodity spellings; its existing `_outlier_temp_ready` guard then lets `build_aggregates.run(conn)` reuse the populated temp table.
- Expected rebuild size: about 30.7M aggregate rows (from 31.8M canonical rows) vs 8.1M today; disk has 221 GB free on the `pgdata/` volume.
- CI: the forecast-tests job has pre-existing failures (13 test files import `pytest`, not in `requirements.txt`; `ci_seed.py` targets the init-only schema without the canonical table). Out of scope here; named in the report.

## Design Notes

- Why `SET LOCAL`: INV-9 requires the rebuild step's memory and planner settings to apply to that step only; `SET LOCAL work_mem` inside the single transaction reverts at commit or rollback.
- Why the pre-check: dropping rows silently is exactly what REQ-08 forbids; the coverage check runs before TRUNCATE, inside the same transaction, so a mapping miss leaves the old store untouched.
- Why no ledger rewrite: the ledger was rebuilt from canonical on 2026-12-16; re-running it would double a ~10-minute rewrite without changing rows. `reconcile` still verifies it daily.

## Plan Change Log

- 2026-12-16 — initial plan written (route full, risk high, hitl).
- 2026-12-16 — built as planned; no deviation from the approved approach. Added `_analyze(conn)` as a seam so the post-commit ANALYZE can be stubbed in tests.

## Review Triage Log

- (empty until review)

## Verification

- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase1_aggregates.py -q` — **12 passed in 21.89s** (6 existing + 6 new: dry-run no-write, apply arg pass-through, invalid `--work-mem`, coverage-gap refusal, transaction-local `work_mem` restore, rollback on count mismatch).
- `cd services/forecast && PGOPTIONS='-c statement_timeout=180000' .venv/bin/python -m pytest tests/test_features.py -q -x` (job `test-features-15`) — **41 passed in 1110.48s (18:30)**, exit 0, with the dual canonical+legacy fixtures.
- `cd services/forecast && .venv/bin/python scripts/rebuild_aggregates.py` (dry run, 18.9 s, read-only) — `{"dry_run": true, "source": "market_intel.mandi_prices", "canonical_count": 31871470, "canonical_first_date": "2020-01-01", "canonical_last_date": "2026-12-16", "store_rows": 8136925, "store_observation_sum": 8422476, "difference": -23448994, "coverage_gaps": {"commodities": 4, "states": 1, "markets": 1883}}` (counts move with live ingestion; `coverage_gaps` is what the masters rebuild closes).
- After user approval only: `--apply`, then `reconcile.report()` aggregate `difference: 0`.
