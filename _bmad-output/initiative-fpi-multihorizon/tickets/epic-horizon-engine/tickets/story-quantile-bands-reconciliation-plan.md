---
title: 'Every served pair carries P10 to P90 and reconciles to its parent aggregate'
type: feature
ticket: '2'
created: '2026-12-16'
status: done
baseline_revision: '7d2904d'
route: full
route_source: auto
risk: high
review: quick
review_source: pinned
lenses_ran: [quick]
review_loop_iteration: 0
context:
  - services/forecast/app/forecasting/horizons.py
  - services/forecast/baselines/persist.py
  - services/forecast/baselines/models.py
  - db/init/011_phase3_baselines.sql
---

# Every served pair carries P10 to P90 and reconciles to its parent aggregate

## Intent

**Traces:** REQ-23, REQ-24; INV-2, INV-4

**Problem:** Story 3.1 built the seven direct point models (`app/forecasting/horizons.py`), but nothing writes a quantile band, and nothing checks that a parent-level forecast agrees with its children. The API contract's `GET /api/v1/forecasts` (epic-api-contract story 1) must read P10–P90 per served pair, and model-portfolio §5 requires reconciliation to be recorded per forecast so accuracy can separate reconciled from unreconciled rows.

**Approach:** Extend `horizons.py` so a horizon engine carries three sibling LightGBM quantile models (P10/P50/P90, `objective="quantile"`, α 0.1/0.5/0.9) trained on the same `direct_training_rows` — P50 keeps the story-3.1 point model untouched as a baseline/consistency check. Add a `bands.py` module with (a) band completion and ordering — a pair without all three ordered quantiles is not complete (`InsufficientHistory`, never served), (b) parent/child reconciliation — pure math over an in-memory tree (mandi → district → state → commodity national, matching the aggregate store's four ids), reporting any parent whose value differs from the sum of its children beyond the stated tolerance, and (c) persistence of served pairs (band + `reconciliation` jsonb) into a new `backtests.horizon_forecasts` table (DDL in `011_phase3_baselines.sql`, applied by `persist.ensure_schema`). Tests in `tests/test_phase3_models.py` (band/order/leakage) and `tests/test_phase3_persist.py` (write, read-back, reconciliation report, negative skew). Engine, baselines, Phase 1–2 code untouched.

## Boundaries & Constraints

**Always:**
- INV-2: quantile features and training targets use only rows dated `<= origin` (reuse `series_until`/`direct_training_rows`; the leakage guard covers the quantile models the same way).
- REQ-23 ordering: P10 <= P50 <= P90 on every completed pair, checked before anything is persisted; a crossed band raises `QuantileOrderError` (fail loud, never auto-swap).
- REQ-23 completeness: a pair without a usable band is not served — it is reported `insufficient_band` with its reason, never persisted as complete.
- REQ-24: parent values come from `build_series` (state grain = reporting-mandi mean, mirroring the aggregate store); `reconcile_parents` compares each parent against its children's sum and returns a report naming every breach with parent name, both values and the difference — reported, never smoothed (no child is overwritten).
- Stated tolerance, one number for the run: `RECON_TOLERANCE_PCT = 0.02` (2 % of the parent value) — written down in the plan, not tuned per run.
- INV-4: the writer touches only `backtests.*`; no settlement, commission, margin or payment code is read or changed.
- INV-9: the live DB check runs inside one transaction (`SET LOCAL statement_timeout`), writes only under a `ZZPhase3` run tag deleted in teardown.

**Never:**
- Never change story-3.1 point-model behaviour (`HorizonEngine` point predictions stay byte-identical), the old `engine.py`, `baselines/backtest.py` models, or the 1.5/2.3 WIP files.
- Never tune the tolerance per run, silently smooth a breach, or overwrite a child to make a parent reconcile.
- Never write to `public.*` forecast tables (the Phase E read contract and `price_forecasts` writer are out of scope — story boundary: this story writes, the API read is epic-api-contract story 1).
- No new migration directory entry (DDL lives in the same `011_phase3_baselines.sql` `ensure_schema` applies); no commit/push.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-23 | Completed pair | fitted 90-day engine | `{p10, p50, p90}` with p10 <= p50 <= p90 | `QuantileOrderError` if crossed |
| REQ-23 | Crossed quantiles | skewed leaf | raise naming the crossed pair | `QuantileOrderError`, nothing written |
| REQ-23 | Missing band | series below `MIN_TRAIN_ROWS` | pair reported `insufficient_band`, not served | `InsufficientHistory` (existing) |
| REQ-23 | Leakage probe | row after origin | run fails, names origin and date | `LeakageError` (existing guard) |
| REQ-24 | Balanced tree | 2 mandis under 1 district | parent difference 0 within tolerance, report `all_reconciled` | — |
| REQ-24 | Parent skewed | parent ≠ children sum beyond 2 % | report row: parent name, parent value, children sum, difference | reported, never corrected |
| REQ-24 | Missing child | district lists a mandi with no forecast | parent value still checked against available children; shortfall named in the report | — |
| REQ-23/24 | Persistence | `write_forecasts` under ZZPhase3 tag | rows land in `backtests.horizon_forecasts` with ordered band + reconciliation jsonb; idempotent re-write; read-back matches | run deleted in teardown |

## Code Map

- `services/forecast/app/forecasting/horizons.py` — add `QUANTILE_ALPHAS`, per-alpha `LGBMRegressor(objective="quantile")` siblings fitted on the same rows; `HorizonEngine.predict_quantiles(dates, prices, origin)`; point `predict` unchanged.
- `services/forecast/app/forecasting/bands.py` — new: `QuantileOrderError`, `complete_band` (order check), `build_tree` (group forecasts by commodity/state/district/mandi), `reconcile_parents` (tolerance math + report), `RECON_TOLERANCE_PCT`.
- `services/forecast/app/forecasting/serve.py` — new: `serve_pair` (fit → predict_quantiles → complete_band → build_tree → reconcile_parents → report unserved), `write_forecasts(conn, run_id, pairs)` inserting into `backtests.horizon_forecasts`.
- `db/init/011_phase3_baselines.sql` — add `backtests.horizon_forecasts` table (+index) after the existing tables; `persist.ensure_schema` applies it unchanged.
- `services/forecast/tests/test_phase3_models.py` — add `QuantileBandTests`, `QuantileLeakageTests`.
- `services/forecast/tests/test_phase3_persist.py` — add `HorizonForecastWriteTests`, `ReconciliationReportTests` (same ZZPhase3 tag/teardown pattern).
- `PLAN.md`, `README.md`, `AGENTS.md` — story 3.2 status (Rule 15).

## Tasks & Acceptance

**Execution:**
- [ ] `horizons.py` — quantile siblings + `predict_quantiles` (point path untouched).
- [ ] `bands.py` — band completion, tree, reconciliation report.
- [ ] `serve.py` — serve pipeline + `write_forecasts`; `011_phase3_baselines.sql` — `backtests.horizon_forecasts` DDL.
- [ ] Tests: `test_phase3_models.py`, `test_phase3_persist.py` new classes (existing tests untouched).
- [ ] Run suites; record results in the plan; update `PLAN.md` / `README.md` / `AGENTS.md`.

**Acceptance Criteria:**
- REQ-23: every completed pair carries ordered P10 <= P50 <= P90; a pair without a band is not served (reported, not written).
- REQ-23 (INV-2): quantile training/features never see a row dated after the origin (leakage probe fails the run).
- REQ-24: reconciliation report names parent, two values and difference for any breach beyond the stated 2 % tolerance; balanced tree reconciles to difference 0; no value is smoothed.
- REQ-23/24: `pytest services/forecast/tests/test_phase3_persist.py` passes — bands and reconciliation jsonb round-trip through `backtests.horizon_forecasts` under a deleted ZZPhase3 tag.

## Implementation Notes

- Built 2026-12-16 on baseline `7d2904d`. Files: `app/forecasting/horizons.py` (`QUANTILE_ALPHAS`, `HorizonEngine.quantile_models`, `predict_quantiles`; point `fit`/`predict` untouched), `app/forecasting/bands.py` (`Band`, `complete_band`, `QuantileOrderError`, `IncompleteBand`, `level_of`, `reconcile_parents`, `breaches`, `annotate_reconciliation`, `RECON_TOLERANCE_PCT = 0.02`), `app/forecasting/serve.py` (`serve_pair`, `serve_many`, `write_forecasts`, `load_forecasts`), `db/init/011_phase3_baselines.sql` (`backtests.horizon_forecasts` + index, CHECK `p10 <= p50 <= p90`), tests in `tests/test_phase3_models.py` (5 classes, 16 new tests) and `tests/test_phase3_persist.py` (2 classes, 9 new tests).
- Reconciliation children: immediate lower level present under the parent (district ← mandi; state ← district else mandi; commodity ← state else district else mandi), sum of child P50, difference = parent − children, reconciled when `|difference| <= tolerance * |parent|`.
- DB read-back has no `name` column; the recomputed report uses the scope label (`district commodity=.. state=.. district=..`), while the stored `reconciliation` jsonb keeps the caller-provided `parent_name` (asserted in `test_reconciliation_recorded_per_forecast`).

## Plan Change Log

- No scope change from the approved plan. One live-check finding: a hand-built crossed scratch band (parent P50 doubled beyond its own P90) was refused with `QuantileOrderError` — the fail-loud behaviour REQ-23 requires; the scratch parent was rebuilt as the per-quantile sum of its children.

## Review Triage Log

**Quick review (2026-12-16, pinned diff on baseline 7d2904d) — findings, 3 patched / 3 rejected:**

| # | Finding | Severity | Action |
|---|---------|----------|--------|
| R1 | `serve_many` returned served rows without their reconciliation records, so a caller handing them straight to `write_forecasts` would store parent rows as unreconciled with no record (model-portfolio §5 wants reconciliation recorded per forecast) | medium | **Patched** — `serve_many` now returns rows annotated via `annotate_reconciliation`; `ServePipelineTests.test_serve_many_annotates_parent_reconciliation_record` covers it |
| R2 | INV-2 was tested at the engine level but not through the serve path a caller actually uses | low | **Patched** — `ServePipelineTests.test_serve_pair_unaffected_by_future_observations`: future observations ×3 leave the served band identical |
| R3 | DDL did not state why only `commodity_id` carries a master FK | low | **Patched** — comment added: 0 is the "level not set" sentinel for state/district/mandi ids |
| R4 | `predict_quantiles` could in principle return NaN quantiles | rejected | `complete_band` already rejects non-finite values (`IncompleteBand`), tested |
| R5 | `reconcile_parents` ignores mandi children when district children exist for a state parent | rejected | by design: immediate lower level present (Design Notes), documented in Implementation Notes |
| R6 | no test for a state-level parent rolling up districts | rejected | commodity→district roll-up is tested; `_children_of` state branch shares the same mechanism, lower value than a duplicate |

**Post-review evidence (2026-12-16, final code):** `pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` → **76 passed in 11.43s**; `pytest tests/test_phase3_persist.py -q` → **15 passed in 1.00s**; live check on commodity 31 / state 15 / district 177 / mandi 1124 (origin 2026-12-11, h=7): served band 1370.64 ≤ 1384.88 ≤ 1445.81, scratch district reconciliation reconciled (difference 0.0, 0 breaches), `ZZPhase3-rev-…` deleted (leftover 0; `backtests.horizon_forecasts` 0 rows).



## Design Notes

- **Where bands are written:** `backtests.horizon_forecasts` mirrors story-3.1's backtests persistence (`ensure_schema` already applies `011_phase3_baselines.sql`; DB tests already write ZZPhase3 tags there). `public.price_forecasts` has `ci_low`/`ci_high` but no P50, no per-run reconciliation record and a different grain (text commodity/mandi); the Phase E read contract will be wired in epic-api-contract story 1, which reads whatever this epic publishes — `backtests.horizon_forecasts` (grain: the four aggregate ids, horizon, band, reconciliation jsonb) is that publish surface for Phase C runs.
- **P50 vs point:** LightGBM's quantile objective at α=0.5 is the honest P50; the story-3.1 point model (squared loss) stays untouched so story 3.1's benchmark numbers remain reproducible. Pairs are served from the quantile head; the point model keeps its benchmark role.
- **Quantile method:** three sibling LightGBM models per horizon, `objective="quantile"`, `alpha` 0.1/0.5/0.9, same 120×0.05 params and identical training rows as the point model. Simple, per-family quantile heads (model-portfolio §2 "quantile objective at P10/P50/P90"); residual/conformal methods are a later family concern.
- **Reconciliation shape (model-portfolio §5):** order is commodity national → state → district → mandi. When the mandi's own history supports the horizon (story-3.1 engine fits it), the mandi forecast stands and the parent aggregate is the sum of children — REQ-24's check is exactly that the parent matches its children; a breach is reported (parent name, parent value, children sum, difference), never smoothed. Reconciliation flag is recorded per forecast row (`reconciliation` jsonb) so accuracy can separate reconciled from unreconciled rows.
- **Parent value:** `build_series` state grain (reporting-mandi daily mean) mirrors `public.daily_mandi_price_aggregates` (`percentile_cont(0.5)` per mandi, mean across mandis at state grain), so parent and children describe the same quantity.
- **Tolerance:** `RECON_TOLERANCE_PCT = 0.02` (2 % of the parent value) — the store aggregates with a median across duplicate mandi rows and a mean across mandis, so parents and children can disagree by a small constant fraction; 2 % absorbs that without hiding a real skew. Fixed for the run (not tuned per run), stated in every report row.
- **Negative case without touching real data:** the skew test runs inside one transaction — write a deliberately skewed parent under the ZZPhase3 tag, run `reconcile_parents` on the read-back, assert the report names the parent and both values, then the teardown rollback deletes everything.

## Verification

**Commands (run on the final code; record real outputs before closing the story):**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` — expected: all story-3.1 tests still pass plus the new band/order/leakage classes.
- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_persist.py -q` — expected: existing persist tests plus `HorizonForecastWriteTests` / `ReconciliationReportTests` pass against the dev DB (`127.0.0.1:5433/market_intel`, preflight first; ZZPhase3 tag deleted in teardown).
- Live serve check (read-only DB reads, writes only under the deleted ZZPhase3 tag) recording one completed pair's ordered band and one reconciliation report.

**Preflight (§0):** `psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -Atc "select current_database(), min(arrival_date), max(arrival_date), count(*) from market_intel.mandi_prices"` → must start `market_intel|2020-01-01|`.

## Code Review

### 2026-12-17

Acceptance review (four lenses run directly: blind-hunter, edge-case-hunter, verification-gap, intent-alignment) over the engine diff since baseline 7d2904d, on top of the quick review recorded above. No high or medium defects; three low notes rejected (churn, not defects).

- [x] [Review][Accept] Story 3.2 accepted — REQ-23/24 verified by `pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → 89 passed and `tests/test_phase3_persist.py -q` → 20 passed (2026-12-17, permanent DB; ordered-band, IncompleteBand, QuantileOrderError, reconciliation tolerance and breach-report tests included).
- Rejected (low): `serve_many` lets a `QuantileOrderError` propagate (the run fails loud and the pair is never written — matches REQ-23 "never served as complete"); `reconciled=false` is persisted for non-parent (mandi) rows, meaning "not a checked parent"; `level_of` casts `mandi_id` with `int(...)` (rows built by `serve_pair` always carry integer ids).
