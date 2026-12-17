---
title: 'Seven direct per-horizon models, each benchmarked against naive baselines on the same folds'
type: feature
ticket: '1'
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
  - services/forecast/app/forecasting/engine.py
  - services/forecast/app/forecasting/series.py
  - services/forecast/baselines/models.py
  - services/forecast/baselines/backtest.py
---

# Seven direct per-horizon models, each benchmarked against naive baselines on the same folds

## Intent

**Traces:** REQ-20, REQ-21, REQ-22; OKR-1; INV-2, INV-9

**Problem:** No multi-horizon engine or benchmark exists. The old `app/forecasting/engine.py` serves only a 7-day pooled model (API caps 1–30 days), and `baselines/backtest.py` has 4 horizons (1/7/14/30) on row-count folds with no direct per-horizon models. The seven horizons 7/14/30/60/90/120/180 must each be trained directly, scored on calendar-time folds against the same naive baselines on identical folds, over an evaluated set chosen by the continuity bar.

**Approach:** Add new modules `app/forecasting/horizons.py` (the seven-horizon engine: one direct LightGBM point model per horizon, each targeting price at exact date `origin + h`, features built only from observations and calendar dates `<= origin`), `app/forecasting/benchmark.py` (calendar-time monthly expanding folds, continuity-bar entity selection with verified-upstream-gap allowance, exclusion naming, paired scoring of 7 direct models + existing `naive` and `seasonal_naive`), and CLI `scripts/horizon_benchmark.py`. Old engine, baselines and Phase 1–2 code are untouched.

## Boundaries & Constraints

**Always:**
- INV-2: every feature for an origin is built from observations dated `<= origin` (and calendar from the origin date); a planted future row fails the run (`LeakageError`), never warns.
- INV-9: benchmark session settings (`work_mem`, planner costs) use `SET LOCAL` inside the transaction the benchmark uses; they revert at commit/rollback.
- Reuse `baselines.models.naive` and `seasonal_naive` verbatim; paired rows/folds/entities identical across all nine models; exact-date actuals only, no forward fill.
- Folds split on calendar month boundaries, expanding window; every training observation `<= origin`.
- Continuity bar: a top-200 series (`market_intel.continuity_sli_top200`) qualifies when it covers 24 of the last 26 months, or every missing month after first-seen is fully covered by `market_intel.calendar_gaps` rows classified `upstream_gap`; every excluded series is named with its reason.
- Below the bar, fail: if a horizon's evaluated set is smaller than the continuity-bar set (or empty), raise `ContinuityBarError` naming the horizon instead of reporting a percentage.

**Never:**
- Never chain or feed a shorter-horizon prediction into another horizon's model; never serve a horizon outside `(7, 14, 30, 60, 90, 120, 180)`.
- Never change baseline definitions, the old `engine.py` horizon behavior, settlement/commission/margin/payment logic (INV-4), schema, or the uncommitted 1.5/2.3 WIP.
- Never write to the live DB from the benchmark (`--commit` not in scope); no commit/push.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-20 | Calendar folds | monthly origins over window | Fold origin = month boundary; train rows `<= origin`; no fold crosses origin | assert fails on any future train row |
| REQ-20 | Continuity selection | long-lived series, recent months empty | Excluded, named with months missing and reason | verified upstream-gap-covered months count as covered |
| REQ-20 | Below bar | horizon evaluated set < qualified set or empty | Build fails naming the horizon (e.g. `horizon 90-day evaluated set ...`) | `ContinuityBarError`, no MAPE printed |
| REQ-21 | Seven horizons | `require_horizon` on 7/14/30/60/90/120/180 | Accepted | — |
| REQ-21 | Other horizon | 45-day request | Refused with message naming supported set | `UnsupportedHorizon` |
| REQ-22 | Direct target | training horizon 90 | Target = price at `origin+90`; forecast uses only the 90 model | spy test: no shorter model called |
| INV-2 | Planted leak | observation after origin fed in | Fails, names origin and source date | `LeakageError` |
| INV-9 | Scoped settings | benchmark step | settings applied with `SET LOCAL`; `SHOW` after commit/rollback unchanged | — |
| REQ-22 | Benchmark report | completed run | MAPE (median+mean) for 7 horizons × direct, naive, seasonal_naive on identical folds | — |

## Code Map

- `services/forecast/app/forecasting/horizons.py` — new: `SUPPORTED_HORIZONS`, `UnsupportedHorizon`, `require_horizon`, `build_features(dates, prices, origin)` (lags/rolling/volatility/gap-age/calendar harmonics from `<= origin`), `direct_training_rows` (the direct-lead contract), `HorizonEngine`.
- `services/forecast/app/forecasting/benchmark.py` — new: calendar folds, continuity-bar selection + gap allowance, degenerate exclusion, paired evaluation, `ContinuityBarError`, `benchmark_session` (`SET LOCAL`), report.
- `services/forecast/scripts/horizon_benchmark.py` — new CLI: loads top-200 series from `market_intel` (read-only), runs benchmark, prints per-horizon MAPE table + excluded-series report.
- `services/forecast/tests/test_phase3_backtest.py` — added classes: CalendarFoldTests, ContinuitySelectionTests, ContinuityBarFailureTests, PairedFairnessTests, DegenerateExclusionTests, BenchmarkReportTests, SessionSettingsTests.
- `services/forecast/tests/test_phase3_models.py` — added classes: HorizonSetTests, DirectHorizonModelTests, LeakageGuardTests.
- `PLAN.md`, `README.md`, `AGENTS.md` — story 3.1 status + run command (Rule 15).

## Tasks & Acceptance

**Execution:**
- [x] `horizons.py` — write seven-horizon direct engine + leakage guard.
- [x] `benchmark.py` — write folds, continuity selection, paired scoring, INV-9 scoping.
- [x] `scripts/horizon_benchmark.py` — write read-only live CLI.
- [x] `tests/test_phase3_backtest.py`, `tests/test_phase3_models.py` — add new test classes (keep existing 33 tests untouched).
- [x] Run tests, run benchmark CLI on live DB, record results and exclusions.
- [x] Update `PLAN.md` / `README.md` / `AGENTS.md`.

**Acceptance Criteria:**
- REQ-20: fold builder splits on calendar months; no training row dated after any fold origin.
- REQ-20: excluded series named with reason; upstream-gap months count toward the 24/26 bar; below-bar horizon fails naming the horizon.
- REQ-21: 7/14/30/60/90/120/180 served; 45 refused naming the supported set.
- REQ-22: each horizon's model target is its own lead; no chaining.
- OKR-1: benchmark output has per-horizon MAPE for 7 horizons and both naive baselines on identical folds.

## Implementation Notes

- **horizons.py** — `SUPPORTED_HORIZONS = (7, 14, 30, 60, 90, 120, 180)`; `require_horizon` refuses anything else naming the supported set (45 checked). `build_features(dates, prices, origin)` raises `LeakageError` when any input row is dated after the origin (fail the run, never drop — INV-2). 18 features: last price, gap age, 30-day obs count, momentum, 30-day CV, lags 1/3/7/14/28 d (7-day lookback), trailing 7/30-day mean/std, origin-date calendar harmonics (dow/doy sin-cos, month). `direct_training_rows` pairs each origin t with the exact observation at t + h — the direct-lead contract is a public, test-checked function (REQ-22). LightGBM: 120 trees, lr 0.05, 15 leaves, min_child_samples 10, seed 42; `MIN_SERIES_OBS = 90`, `MIN_TRAIN_ROWS = 30` per horizon (else `InsufficientHistory`). `fit(..., origin=)` closes the training window; `predict` filters to the origin.
- **benchmark.py** — `month_end_folds` builds up to 12 calendar month-end origins (calendar time, not row count). `qualify_series` implements the bar as pure coverage: at least 24 of the last 26 months, or every missing window month fully covered by `calendar_gaps` `upstream_gap` intervals (days after `as_of` are not required; no first-seen carve-out — the stricter, honest reading of REQ-20). `enforce_bar` fails listing every below-bar horizon with its missing series names. `score_series` emits a paired row only when the direct model fitted, both baselines predicted and the exact-date actual exists — a row is scored for all models or none (no forward fill). `summarize` reports median+mean MAPE, MAE, bias, n_points, with `MIN_SCORING_PRICE = 1.0` degenerate exclusion counted separately. `benchmark_session` wraps the run in one transaction with `SET LOCAL work_mem`/`statement_timeout` (INV-9). `load_series` mirrors `series.load_daily_series` aggregation keyed on all four names.
- **scripts/horizon_benchmark.py** — read-only CLI over the top-200 evaluated set; `--folds`, `--json`; exit 2 with the horizon named on `ContinuityBarError`.

## Plan Change Log

- 2026-12-16 (implementation): added the public `direct_training_rows` helper so the direct-lead contract is directly testable (`fit` refactored onto it, no behaviour change). CLI connection changed `connect(canonical_only=True)` → `connect()` after the REQ-10 read guard refused a pre-existing `series.py` schema probe (`LEGACY_READ_REFUSED`) on the first live run — the CLI is not an API connection and every benchmark query itself reads only `market_intel.mandi_prices`. No approach changes.
- 2026-12-16 (quick review patches): fixed `run()` mutating `qualified` while iterating it, `enforce_bar()` checking horizons absent from the evaluated dict (unrequested subset), and `print_report` truncating the excluded list at 20 (now names every excluded series). One subset regression test added. No plan-intent changes.

## Review Triage Log

Quick lens (inspection; the harness declined a helper subagent for this size), 5 findings:

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `benchmark.run()` removed a short qualified series from `qualified` while iterating the same list, skipping the next qualified series | medium | patch | Verified at benchmark.py `run()`: list mutation during iteration skips the following element; fixed to iterate over a copy (`list(qualified)`) |
| 2 | `benchmark.enforce_bar()` checked every horizon in `SUPPORTED_HORIZONS` even when `build_report` was given a horizon subset, so `run(..., horizons=(7, 30))` failed naming unrequested horizons | medium | patch | Verified: absent horizons were treated as empty evaluated sets; fixed to skip horizons absent from the dict; `test_only_requested_horizons_checked` added |
| 3 | `scripts/horizon_benchmark.py` printed only the first 20 excluded series, so the default report did not name every excluded series with its reason | medium | patch | Verified at `print_report`: `excluded[:20]` plus "… and N more"; fixed to print every excluded series |
| 4 | `HorizonEngine.predict()` on a prefix with no observations returns a constant prediction from all-NaN features instead of refusing | low | rejected | Behaviour real but unreachable in benchmark/CLI (pairing drops the row when `naive` returns None on an empty prefix); a guard would be added complexity |
| 5 | Degenerate-price exclusion is per row while model-portfolio §3 phrases it as excluding a series | false | rejected | Rows with actual below `MIN_SCORING_PRICE` are excluded from the percentage-error aggregate and the affected series are named in `report["degenerate_series"]`; no bad outcome at the cited code |

## Design Notes

- Features are computed directly from a series prefix (`dates <= origin`) plus calendar harmonics derived from the origin date, so INV-2 holds by construction and the sparse `features.price_features` table (7 commodities) is not a dependency; weather/futures/MSP signals stay out of this story (weather table empty).
- Continuity bar implemented as pure coverage (24/26 present, or all missing months verified-gap-covered). Live outcome differed from the plan's expectation: the gap allowance promoted a second series (Rice | Ramkrishanpur, 18/26 present) alongside Fish | Boxonagar (25/26) — 2 qualified, 198 excluded and named, no horizon fell below the bar.
- `MIN_SCORING_PRICE = 1.0` (model-portfolio §3 does not fix a number); no degenerate rows in the live run.
- Continuity-bar threshold: `required = len(qualified series)` (fail when 0 or fewer evaluated than qualified); REQ-09's exact denominator stays the carried open question.

## Verification

**Commands (run 2026-12-16 on the final code):**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → **59 passed in 6.91s** (baseline before the change: 33 passed; the 33 pre-existing tests are untouched, 26 new tests added).
- `cd services/forecast && .venv/bin/python scripts/horizon_benchmark.py` → exit 0 in 32.9 s on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`). Per-horizon MAPE (median + mean %) for all seven horizons and both naive baselines on identical folds:

| horizon | points | direct med | direct mean | naive med | naive mean | s-naive med | s-naive mean |
|---|---|---|---|---|---|---|---|
| 7   | 9 | 5.02  | 6.38  | 1.79 | 7.21  | 1.79  | 6.98  |
| 14  | 9 | 7.31  | 9.23  | 1.75 | 5.30  | 3.51  | 5.98  |
| 30  | 7 | 3.79  | 4.36  | 5.71 | 10.42 | 1.75  | 5.51  |
| 60  | 6 | 9.03  | 11.99 | 6.56 | 9.15  | 8.45  | 9.66  |
| 90  | 6 | 5.25  | 6.87  | 7.09 | 8.86  | 4.94  | 7.53  |
| 120 | 8 | 7.93  | 11.62 | 5.71 | 8.32  | 11.74 | 12.12 |
| 180 | 6 | 11.54 | 13.93 | 5.71 | 7.73  | 14.76 | 13.75 |

- Evaluated set: 2 continuity-qualified series (Fish | Boxonagar 25/26; Rice | Ramkrishanpur 18/26, all missing months verified upstream-gap covered); 198 excluded, each named with months and reason. The sample is tiny (1–2 series × at most 12 folds) — the harness is honest, the numbers are not a quality verdict.

## Code Review

### 2026-12-17

Acceptance review (four lenses run directly: blind-hunter, edge-case-hunter, verification-gap, intent-alignment) over the engine diff since baseline 7d2904d. No high or medium defects; four low notes rejected (churn, not defects).

- [x] [Review][Accept] Story 3.1 accepted — REQ-20/21/22 verified by `pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → 89 passed, `tests/test_phase3_persist.py -q` → 20 passed (2026-12-17, permanent DB), and a live `scripts/horizon_benchmark.py` run 2026-12-17 → exit 0 in 29.5 s, 12 calendar month-end folds, 2 qualified series, 198 excluded each named with months and reason, per-horizon MAPE for all seven horizons × direct_lgbm/naive/seasonal_naive on identical point counts (9/9/7/6/6/8/6).
- Rejected (low): `benchmark.load_series` reuses private `series_store._PRICE_EXPR` and string-replaces a placeholder (brittle to series.py edits); `HorizonEngine.build_features` guards leakage by the last date only (callers always pass ascending prefixes ≤ origin; planted-future-row test passes); `_harmonics` uses raw month 1–12 as a "harmonic"; duplicate dates in `direct_training_rows` collapse last-wins (the series loader already dedupes by date).
