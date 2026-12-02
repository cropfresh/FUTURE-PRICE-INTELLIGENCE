# Phase 3 — Baseline Models & Walk-Forward Backtests

**STATUS:** APPROVED - implemented (code, schema, tests done; production run gated on the Phase 2 rebuild + full suite)
**LAST UPDATED:** 2026-11-26
**STATUS EVIDENCE:** 2026-11-26 — `tests.test_phase3_models` + `test_phase3_backtest` + `test_phase3_persist`: `Ran 39 tests — OK`; scoped CLI dry run `scripts/phase3_backtest.py --commodity "Ragi (Finger Millet)" --grain state` produced a full 16-row leaderboard on live data (22 shared points, 0 approved — the n>=30 gate rejecting small samples). `db/init/011_phase3_baselines.sql` applied to the dev DB (schema `backtests` created).

## Scope (as approved)

- Models: `naive`, `seasonal_naive`, `ma7`, `ma30` — `baselines/models.py`, pure functions.
- Rolling-origin walk-forward only: origins anchored at the series' first observation, spaced 30 days, eligibility >= 30 obs total and >= 10 obs in the prior 90 days, last 12 eligible origins kept (`baselines/backtest.py`).
- Horizons: 1, 7, 14, 30 calendar days; a point scores only when an actual price exists on the exact target date — actuals are never forward-filled.
- Evaluation units: Ragi (Finger Millet), Tomato, Onion, Beans in Karnataka, at two grains — `mandi` (per-mandi series, pooled into a mandi_id=0 decision row) and `state` (daily mean of reporting mandis' modal price, mandi_id=0).
- Every model is scored on the identical paired point set per (series, horizon): a point any model cannot predict is dropped for all models — rel-MAE comparisons are exact.
- Approval contract: a (model, commodity, grain, horizon) row is approved only when MAE < naive's AND MAE < seasonal_naive's on the same points, with n_points >= 30. Nothing that fails this may pass to Phase 4 deployment.

## Metrics (`backtest.evaluate`)

MAE, RMSE, WAPE (sum|err|/sum(actual) — safe for near-zero prices, replaces MAPE), MASE (fold MAE over the mean one-step naive error of consecutive observed pairs at or before the origin), rel-MAE vs naive and vs seasonal_naive (strict < 1 ⇒ beats flag), n_folds, n_points, `approved`.

## Store (`db/init/011_phase3_baselines.sql`)

- `backtests.backtest_runs` — run_tag (unique, idempotent upsert), model_version `baseline-v1`, feature_version, git SHA, config JSONB.
- `backtests.baseline_predictions` — run_id, model, grain, commodity/state/district/mandi ids, origin_date, horizon_days, target_date, y_pred, y_actual.
- `backtests.baseline_metrics` — the metrics above + beats flags + approved.
- `backtests.v_baseline_leaderboard` — per-run leaderboard with MAE rank and approve/reject verdict; decision rows are grain='state' or mandi_id=0 (pooled), other mandi rows are drill-down.

## CLI

`scripts/phase3_backtest.py [--commodity NAME]... [--state Karnataka] [--grain state|mandi|both] [--run-tag TAG] [--commit]` — default scope is the four KA crops, both grains. Dry run prints the leaderboard; `--commit` persists under a run tag.

## Tests (39)

- `test_phase3_models.py` (18): hand-checked naive across gaps, seasonal fallback chain incl. the future-direct-lookback leak guard (target−7d used only when <= origin), trailing-calendar MA windows with min-obs fallback, guards, determinism.
- `test_phase3_backtest.py` (15): origin spacing/cap/eligibility, exact-date actuals only, paired fairness, hand-computed MAE/RMSE/WAPE/MASE on a rising series, approval rule (tie ⇒ reject; n<30 ⇒ reject), zero-actual WAPE NULL, causality (mutate+delete all observations after a cut ⇒ byte-identical earlier predictions and fold scales), no-prediction-reads-beyond-origin.
- `test_phase3_persist.py` (6): real dev DB, ZZPhase3 tag cleaned up — run idempotency, row counts, in-memory↔stored metric equality, upsert-not-duplicate, leaderboard round-trip, cascade delete.

## Gate (open)

The production `--commit` run waits for: full-store rebuild `phase2-full-rebuild` to finish, the complete suite green, checksum diff (1,549 keys, md5 6f0e9d7eeb0b) unchanged on earlier rows, and the leakage probe re-run (PLAN.md §13). Raw data is never modified by any Phase 3 step.

## Known data facts feeding Phase 3

Arrivals are absent feed-wide (never silently imputed); 1,384 mandis lack geometry; Karnataka Ragi/Tomato/Onion feed stops 2026-04-17/18 while Beans (KA) flows to 2026-11-26 — see `docs/forecasting/PHASE_2_FEATURE_PIPELINE.md` (Known limitations).
