---
title: 'Every scored forecast carries its error, bias, direction and bucket'
type: feature
ticket: '1.1'
created: '2026-12-14'
status: reviewed
baseline_revision: '0b33c75'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: ["quick", "edge-case-hunter", "verification-gap"]
review_loop_iteration: 1
context: ["services/forecast/lab/eval_forensics.py", "db/migrations/025_evaluation_integrity_repair.up.sql", "services/forecast/app/forecasting/engine.py"]
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** REQ-01, REQ-02, REQ-03, OKR-2, INV-5, INV-9

**Problem:** The scoring path now writes percent error, signed bias, direction and a true `lead_days`, but three things the story demands are still missing: the stored `horizon_bucket` is generated from the *requested* `horizon_days` (migration 023), the repair pass fills lead and bias but never percent error or direction, and nothing records OKR-2's four-field population after a daily run. Measured today on the live table (559 rows): `pct_error` 559, `bias` 559, `direction` 558, `lead` 559 — one re-derivable direction NULL and no row whose stored bucket yet disagrees, so the bucket defect is latent, not visible.

**Approach:** Make the stored bucket a function of `lead_days` alone (one definition, the one `v_live_accuracy_by_horizon` already uses), extend the forensics repair to re-derive percent error and direction, gate every write behind `--apply` (dry run otherwise, per the standing write policy), have the forensics audit name one measured divergence cause and print the SQL that reproduces it, and log the four-field population share to a small run-log table at the end of each daily run.

## Boundaries & Constraints

**Always:** `INV-5` — every evaluation row keeps stating the arrival date it was scored against (`actual_arrival_date`), never implied. `INV-9` — `work_mem` and `enable_nestloop` are set with `SET LOCAL` inside the repair's own transaction, so they never outlive the step. Settlement, commission and margin logic are untouched; price intelligence stays advisory.

**Never:** No live write without `--apply` and the user's written approval. No restating of accuracy figures already published for horizons whose fields are complete. No change to `engine.py`'s scoring maths or to `horizon_days` (it stays the run's window offset). No touching `epic-entity-signals` or `epic-horizon-engine` work — entity keys and multi-horizon models are theirs.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-01 | Bucket from true lead | `horizon_days=14`, `lead_days=2` | `horizon_bucket='1-3'` | NULL `lead_days` yields NULL bucket |
| REQ-01 | Bucket labels | lead 0 / 1-3 / 4-7 / 8-14 / 15-30 / 31+ | `'0'`,`'1-3'`,`'4-7'`,`'8-14'`,`'15-30'`,`'31+'` | Same set the horizon view publishes |
| REQ-01 | Same key twice | Two upserts on one commodity/mandi/date/horizon/model | Exactly one row | `ON CONFLICT` on the unique key |
| REQ-02 | Backfill residue | `pct_error` NULL, `actual_price > 0` | Dry run reports the row; `--apply` re-derives `pct_error` and `direction_correct` | Rows with no observed price are skipped, never zeroed |
| REQ-02 | Unscorable | No observed price for the target date | No evaluation row written; audit counts it unscored | Engine returns 0, writes nothing |
| REQ-03 | Divergence | Live mean MAPE outside the backtest band | One named cause plus the SQL that reproduces it | No divergence named when inside the band |
| INV-9 | Planner scope | Repair runs | `SET LOCAL` only; settings revert on commit | Settings applied inside the repair transaction |

</frozen-after-approval>

## Code Map

- `db/migrations/025_evaluation_integrity_repair.up.sql` — created `lead_days`, `bias_error`, `bias_pct`, the unique key and the honest views; the shape 026 must preserve.
- `db/migrations/023_evaluation_integrity.up.sql:43` — the `horizon_bucket` generated column built on `horizon_days`; the defect.
- `services/forecast/app/forecasting/engine.py:392-483` — `evaluate_yesterday`: skips when no actual (`continue`), computes `lead_days` from `data_cutoff`, upserts all four fields. Correct; do not change.
- `services/forecast/lab/eval_forensics.py` — `AUDIT_SQL` dict, `audit()`, `repair()`, `verify()`; the surface to extend.
- `services/forecast/scripts/daily_job.py:101` — `run()`; where the population share is recorded.
- `services/forecast/tests/test_accuracy_gates.py:138` — `EvaluationLeadAndBias`; DB-backed tests run against the live dev DB.
- Dependent objects on `horizon_bucket`: index `idx_forecast_evaluations_bucket`, views `v_evaluation_baseline` and `v_live_accuracy_by_model` — `ALTER COLUMN ... SET EXPRESSION` rewrites them safely; do not drop the column.
- `v_live_accuracy_by_horizon` (025) — the bucket CASE the stored column must match exactly.

## Tasks & Acceptance

**Execution:**
- [x] `db/migrations/026_evaluation_bucket_from_lead.up.sql` — `SET EXPRESSION` the bucket onto `lead_days`; add `market_intel.evaluation_quality_log` — one bucket definition, and OKR-2 needs a home.
- [x] `db/migrations/026_evaluation_bucket_from_lead.down.sql` — restore the 023 expression, drop the log table.
- [x] `services/forecast/lab/eval_forensics.py` — add `population` and `divergence` audits, `name_cause()`, `--show-sql`, `--apply` gating, `pct_error`/`direction_correct` re-derivation, `SET LOCAL` — covers REQ-01 second clause, REQ-02, REQ-03.
- [x] `services/forecast/scripts/daily_job.py` — record the four-field share after scoring — OKR-2. The share itself lives in `app/health.py` (`field_population`, `record_field_population`) so the audit and the metric share one query.
- [x] `services/forecast/tests/test_accuracy_gates.py` — bucket-definition test, unscored-forecast test, dry-run-no-write test.
- [x] `docs/forecast/live_monitoring.md` and `PLAN.md` — bucket definition, `--apply` gate, status evidence.

**Acceptance Criteria:**
- REQ-01: WHEN a scored forecast is persisted, the row shall carry percent error, signed bias, direction and bucket.
- REQ-01: WHEN `lead_days` and `horizon_days` disagree, `horizon_bucket` shall follow `lead_days`.
- REQ-01: WHEN two scoring passes cover one key, exactly one evaluation row shall remain.
- REQ-02: WHEN a row has a NULL percent error and a positive observed price, the dry run shall report it and `--apply` shall fill it.
- REQ-02: WHEN no observed price exists, the platform shall write no evaluation row and count the forecast as unscored.
- REQ-03: WHEN live error leaves its backtest band, the diagnostic shall name one measured cause and print the query reproducing it.
- OKR-2: WHEN the daily run finishes, the share of scored rows carrying all four fields shall be recorded.

## Implementation Notes

- The `--repair` dry run is a real transaction (`BEGIN` … `ROLLBACK`), so the counts it reports are exact; `repair(conn, apply, commodity=...)` scopes to one commodity so tests never touch live rows.
- The daily job's population write is fail-soft: a missing 026 raises a `job_alerts` warning instead of stopping tomorrow's forecasts.
- `test_bucket_follows_true_lead_not_requested_horizon` self-skips until 026 is applied; it asserts the `1-3` bucket for a lead-1 row whose requested horizon is 14.
- `name_cause()` returns `(key, sentence, sql_key)` because a cause's reproducing query is not always the query that detected it (the statistic cause is detected in `live`/`benchmark`, reproduced by the `live` query).

## Plan Change Log

- 2026-12-14: the population metric moved from `daily_job.py` into `app/health.py` so the console audit and the recorded metric cannot drift; approved in-place as a smaller change with the same behaviour.

## Review Triage Log

- **quick — INV-5 unverified [patched]:** `verify()` asserted the bias sign, look-ahead flags, unique key and bucket but not the invariant that every scored row states its `actual_arrival_date`. Added assertion `every_scored_row_states_arrival_date` (8th).
- **edge-case-hunter — unused import [patched]:** `datetime as dt` was imported in `lab/eval_forensics.py` but no longer used. Removed.
- **verification-gap — unscoped CLI repair untested [patched]:** only the commodity-scoped path had coverage; `python -m lab.eval_forensics --repair` (the CLI's unscoped run) was never exercised. Added the unscoped dry-run call to `test_repair_is_a_dry_run_until_apply` (rolled back, no writes).
- **edge-case-hunter — params dict without placeholders [false]:** psycopg3 tolerates an unused named parameter; confirmed empirically before changing anything.
- **edge-case-hunter — `--apply` without `--repair` is a silent no-op [no-change]:** documented in the flag's help text; guarding it adds surface without guarding state.
- **verification-gap — `record_field_population` has no direct test [accepted]:** a test would insert a misleading row into the OKR-2 log; the same query backs the audited console report and a missing table raises a visible `job_alerts` warning by design.

## Design Notes

The bucket gets exactly one definition, the label set `v_live_accuracy_by_horizon` already publishes: `'0'`, `'1-3'`, `'4-7'`, `'8-14'`, `'15-30'`, `'31+'`, NULL when `lead_days` is NULL. `SET EXPRESSION` rewrites the two dependent views and the index without dropping them; it needs PostgreSQL 17+, and the dev cluster and cloud image are 18.7, so the down migration restores the 023 text verbatim. The API's own live-by-horizon query (`app/main.py:285`) keeps its separate `'15+'` label — that is a display surface outside this story, noted rather than changed.

Repair writes only with `--apply`; `--repair` alone is a dry run that prints the row counts it would change. The population query lives in `eval_forensics.py` as `field_population(conn)` and `daily_job` imports it, so the console audit and the recorded metric cannot drift apart.

## Verification

**Commands:**
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/026_evaluation_bucket_from_lead.up.sql` -- expected: `ALTER TABLE`, log table created; run only with the user's written approval
- `.venv/bin/python lab/eval_forensics.py` -- expected: population share, residual NULL count, named cause with its query
- `.venv/bin/python -m pytest tests/test_accuracy_gates.py -k EvaluationLeadAndBias -q` -- expected: pass
- `.venv/bin/python -m pytest tests/test_accuracy_gates.py -q` -- expected: pass, no regression
