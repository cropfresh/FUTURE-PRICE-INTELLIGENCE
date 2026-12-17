---
title: 'A champion chosen out of time, or the naive baseline served instead'
type: feature
ticket: '3'
created: '2026-12-16'
status: done
baseline_revision: '7d2904d'
route: full
route_source: auto
risk: high
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
context:
  - services/forecast/app/forecasting/selection.py
  - services/forecast/app/forecasting/benchmark.py
  - services/forecast/app/forecasting/serve.py
  - services/forecast/app/forecasting/bands.py
  - db/init/011_phase3_baselines.sql
---

# A champion chosen out of time, or the naive baseline served instead

## Intent

**Traces:** REQ-25, REQ-26; OKR-6; INV-2, INV-9

**Problem:** Stories 3.1 and 3.2 score candidates on identical out-of-time folds and write ordered bands, but nothing records which candidate is each (entity, horizon) pair's champion, nothing reports champion coverage over served pairs, and a pair whose best candidate loses to naive still gets the ML band. Model-portfolio §6: champion = lowest median MAPE on the walk-forward folds; naive/seasonal-naive are "championships, not fallbacks"; every served forecast carries champion name, fold count, observation count and measured error.

**Approach:** Add champion selection to `app/forecasting/selection.py` (keeping the existing `top_pairs` untouched) and a `backtests.horizon_champions` registry in `db/init/011_phase3_baselines.sql`:
- `select_series(label, dates, prices, folds, horizons)` reuses `benchmark.score_series` (paired out-of-time rows per `(series, horizon)`) and computes per-candidate median MAPE; `choose_champion(per_model)` picks the lowest-error candidate with a stated deterministic tie rule; records champion, median MAPE it won on, naive MAPE, fold set (origins), fold count, observation count, baseline-served flag and reason.
- REQ-26: if the lowest-error candidate is a baseline (`naive` or `seasonal_naive`), `baseline_served = true` and the reason names the best non-baseline candidate and both errors; that is a served outcome, not an error.
- Served output (`served_forecast(dates, prices, horizon, origin, record)`): direct champion → the 3.2 quantile band unchanged; baseline champion → served point = the baseline's `baselines.models.predict` value (so the served value traces to the baseline), band from the winning baseline's out-of-time fold residuals (`p10 = point + q10`, `p90 = point + q90`, clamped so `P10 <= point <= P90`), validated through `bands.complete_band`. Rows still write via `serve.write_forecasts`.
- Registry: `write_champions` / `load_champions` / `champion_coverage(conn, run_id)` — coverage joins `backtests.horizon_forecasts` (served pairs) to `backtests.horizon_champions` and reports the share covered plus missing pairs.

## Boundaries & Constraints

**Always:**
- INV-2: every fold origin is a month end from `benchmark.month_end_folds`; `score_series` trains each candidate on the prefix `<= origin` (leakage guard) and only scores the held-out actual at `origin + horizon`; a fold whose target is unobserved is skipped, never filled.
- Out-of-time only: selection consumes only `benchmark.score_series` rows; no in-sample error path exists.
- Stated tie rule (never insertion order): equal median MAPE → prefer `naive`, then `seasonal_naive`, then `direct_lgbm` (the simpler baseline wins a tie, so a tie with naive is baseline-served per REQ-26).
- REQ-26 is a served outcome: selection returns a record with `baseline_served=True` and a reason naming the losing candidate; it never raises or retries.
- Every record carries evidence: `champion`, `mape` (median MAPE %), `naive_mape`, `per_model`, `fold_set` (ISO origins), `fold_count`, `n_obs`, `baseline_served`, `reason`.
- INV-9: when selection touches the DB it runs inside `benchmark.benchmark_session` (`SET LOCAL work_mem`, `statement_timeout`); nothing session-level.
- Degenerate rows (`actual < benchmark.MIN_SCORING_PRICE`) are excluded from MAPE, matching the benchmark.
- Keep `selection.top_pairs` byte-identical (used by `scripts/backtest.py`).

**Never:**
- Never choose a champion on in-sample error, never break a tie by order of keys in a dict, never silently gate on accuracy floors (epic-horizon-policy owns floors).
- Never overwrite the 3.2 band for a direct champion, never serve the losing candidate's point when the baseline is champion.
- No public API / dashboard change, no `public.*` table writes; only `backtests.horizon_champions` + `backtests.horizon_forecasts`.

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-25 | Direct candidate wins | direct median 8 %, naive 12 %, seasonal 10 % | champion `direct_lgbm`, `baseline_served=False`, reason cites error vs naive | — |
| REQ-25 | Record evidence | completed selection | `fold_set`, `fold_count`, `n_obs`, `mape`, `per_model` present on every record | — |
| REQ-25 | Every served pair championed | run with N served pairs, N records | coverage share 1.0 (100 %) | — |
| REQ-25 | Missing champion | one served pair lacks a record | share < 1, `missing` lists the pair keys | reported, not hidden |
| REQ-25 | Empty served set | zero served pairs | `served_pairs=0`, `share=None` | — |
| REQ-25 | Tie direct = naive | exact equal median MAPE | champion `naive`, `baseline_served=True` (stated rule) | — |
| REQ-25 | Tie order-independence | candidates supplied in shuffled order | identical champion | — |
| REQ-26 | Best candidate loses to naive | direct 15 %, naive 12 %, seasonal 20 % | champion `naive`, `baseline_served=True`, reason names `direct_lgbm` and both errors | served outcome |
| REQ-26 | Seasonal-naive beats all | seasonal 9 %, direct 15 %, naive 12 % | champion `seasonal_naive`, `baseline_served=True`, reason names `direct_lgbm` | served outcome |
| REQ-26 | Served value traces to baseline | baseline champion pair | served `p50` == `baselines.predict(champion, prefix, origin, horizon)`, ordered band around it | `bands.complete_band` |
| REQ-26 | Direct champion served band | direct champion pair | served band identical to `serve.serve_pair` (3.2) | `bands.complete_band` |
| INV-2 | Unobserved fold target | fold target after last observation | fold skipped from scored rows / fold set | — |
| INV-2 | Planted future row | observation after origin | `score_series` / `HorizonEngine.fit` raises `LeakageError` | existing guard |

## Code Map

- `services/forecast/app/forecasting/selection.py` — keep `top_pairs`; add `CANDIDATES`, `TIE_ORDER`, `ChampionError`, `series_stats(rows)`, `choose_champion(per_model)`, `select_series(label, dates, prices, folds, horizons)`, `residual_band(point, errors)`, `served_forecast(dates, prices, horizon, origin, record, *, entity)`, `write_champions(conn, run_id, records)`, `load_champions(conn, run_id)`, `champion_coverage(conn, run_id)`.
- `db/init/011_phase3_baselines.sql` — add `backtests.horizon_champions` table (+ run index): keys matching `horizon_forecasts`, `champion` CHECK in the three candidate names, `mape`, `naive_mape`, `fold_count`, `fold_set jsonb`, `n_obs`, `per_model jsonb`, `baseline_served`, `reason NOT NULL`, `selected_at`.
- `services/forecast/tests/test_phase3_models.py` — add `ChampionSelectionTests`, `ChampionCoverageTests`, `BaselineServedOutputTests`.
- `services/forecast/tests/test_phase3_persist.py` — add `ChampionRegistryTests` (write/read-back, coverage query, missing-champion case, under deleted ZZPhase3 tag).
- `PLAN.md`, `README.md`, `AGENTS.md` — story 3.3 status (Rule 15).

## Tasks & Acceptance

**Execution:**
- [ ] `selection.py` — stats, tie rule, records, baseline-served output, registry I/O, coverage query.
- [ ] `011_phase3_baselines.sql` — `backtests.horizon_champions` DDL.
- [ ] Tests in `test_phase3_models.py` and `test_phase3_persist.py`.
- [ ] Run suites (preflight §0), record results, update Rule 15 docs.

**Acceptance Criteria:**
- REQ-25: every selection record carries the lowest-median-MAPE champion, its fold set, fold count, observation count and error; tie rule is the stated fixed order, never insertion order.
- REQ-25 (OKR-6): coverage report joins served pairs to the registry and reports the share, 1.0 when every pair is covered, with missing pairs named.
- REQ-26: a pair whose best candidate loses to naive is served the baseline with `baseline_served=True` and a reason naming the losing candidate; the served point equals `baselines.predict(champion, …)`.
- REQ-26 (INV-2): folds are out-of-time month ends; unobserved fold targets are skipped; no in-sample error path.
- Registry round-trips through `backtests.horizon_champions` under a deleted ZZPhase3 tag; `pytest services/forecast/tests/test_phase3_models.py` and `test_phase3_persist.py` pass.

## Implementation Notes

- Built 2026-12-16 on baseline `7d2904d`. Files: `app/forecasting/selection.py` (champion selection: `series_stats`, `choose_champion`, `select_series`, `residual_band`, `served_forecast`, registry `write_champions`/`load_champions`, coverage `coverage_summary`/`champion_coverage`; legacy `top_pairs` untouched), `db/init/011_phase3_baselines.sql` (`backtests.horizon_champions` with champion CHECK, positive fold/obs counts, run index; delete-cascades with the run), tests: `ChampionSelectionTests`, `ChampionCoverageTests`, `BaselineServedOutputTests` in `test_phase3_models.py` (13) and `ChampionRegistryTests` in `test_phase3_persist.py` (5).
- The live check first picked a sparse mandi series whose month-end fold targets were unobserved — `select_series` correctly returned no records for it (INV-2: unobserved targets are skipped, never filled); the check was rerun on a benchmark-qualified series with scored folds.
- `SeriesKey` carries names only; the scratch registry write resolved commodity/state/district/mandi ids from the Phase 1 masters by name.

## Plan Change Log

- No scope change from the approved plan. The live check moved from `daily_mandi_price_aggregates` to the benchmark's canonical series loader after the first chosen mandi had no scored month-end folds (the skip is the specified INV-2 behaviour, not a defect).

## Review Triage Log

## Design Notes

- **Candidates now:** `benchmark.MODEL_NAMES = ("direct_lgbm", "naive", "seasonal_naive")` — the three candidates the 3.1 benchmark scores on identical paired fold rows. Adding XGBoost/CatBoost/Ridge/ensemble is a portfolio decision (epic note), not this story's change; `choose_champion` is candidate-list agnostic so a wider `per_model` dict works when added.
- **Error metric:** median MAPE (%) per candidate on the scored fold rows, matching model-portfolio §6 ("lowest median MAPE on the walk-forward folds"); rows below `MIN_SCORING_PRICE` are dropped like the benchmark.
- **Tie rule (REQ-25 must-not):** fixed preference `naive` → `seasonal_naive` → `direct_lgbm` on exact ties; baseline wins ties, so a direct tie with naive is baseline-served, consistent with REQ-26 "does not beat".
- **Fold set recorded:** the origins actually scored for that `(series, horizon)` — folds whose target actual is missing are absent, so the recorded evidence is exactly the folds the error was measured on.
- **Baseline-served band:** baselines are point-only (model-portfolio §2), so the band is empirical: signed errors `actual − prediction` on the winning baseline's scored out-of-time folds give q10/q90; `p10 = min(point + q10, point)`, `p90 = max(point + q90, point)`, `p50 = point`. Clamped at the point so `P10 <= P50 <= P90` holds by construction and validated by `bands.complete_band`; no post-origin value enters.
- **Direct champion band:** unchanged 3.2 quantile band from `serve.serve_pair`; the champion's measured error stays the point model's benchmark error (model-portfolio's family error), documented on the record.
- **Registry shape:** `backtests.horizon_champions` is keyed like `backtests.horizon_forecasts` (`run_id`, four aggregate ids, `origin_date`, `horizon_days`) so coverage is a left join on the served pairs of the same run, and delete-cascades with the run in tests.
- **Selection globals are per pair:** a champion is chosen per `(entity, horizon)` — no horizon blending, no cross-entity sharing.

## Verification

**Commands (run on the final code; record real outputs before closing the story):**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` — expected: all existing tests pass plus the new selection/coverage/baseline-served classes.
- `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_persist.py -q` — expected: existing persist tests plus `ChampionRegistryTests`, ZZPhase3 tag deleted in teardown.
- Live selection check: run `select_series` on a real qualified series (read-only DB read) and a scratch registry write under a deleted ZZPhase3 tag, printing a champion record and the coverage query.

**Preflight (§0):** `psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -Atc "select current_database(), min(arrival_date), max(arrival_date), count(*) from market_intel.mandi_prices"` → must start `market_intel|2020-01-01|`.

## Code Review

### 2026-12-17

Acceptance review (four lenses run directly: blind-hunter, edge-case-hunter, verification-gap, intent-alignment) over the engine diff since baseline 7d2904d. No high or medium defects; five low notes rejected (churn, not defects).

- [x] [Review][Accept] Story 3.3 accepted — REQ-25/26 verified by `pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → 89 passed and `tests/test_phase3_persist.py -q` → 20 passed (2026-12-17, permanent DB; tie order, baseline-served flag and reason naming the losing candidate, fold set/errors, registry upsert and coverage share all covered).
- Rejected (low): `residual_band` clamps at the point so a same-sign error set gives a degenerate band (documented by construction); `fold_errors` include below-`MIN_SCORING_PRICE` rows the MAPE aggregate excludes; `write_champions` relies on the DB CHECK for valid champion names; `top_pairs` interpolates int-cast `recent_days` into SQL text; `coverage_summary` missing pairs are tuples while `champion_coverage` returns dicts.
