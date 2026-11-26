# Forecast system changelog

## 2026-11-25 — Honest-evaluation overhaul

Fixed
- Backtest and serving engine now load the identical daily series through
  `app/forecasting/series.py` (VWAP with mean fallback; was `min(modal_price)`
  in backtest vs raw rows in the engine).
- Monotonic forecast clamp replaced by `FPI_CONSTRAINT` config
  (`none` default — decreases allowed; `daily_pct` ±15% clamp;
  `range_floor_ceiling`).
- Forecast rows carry `model_version`, `data_cutoff_date`,
  `aggregation_method`, `forecast_generated_at`, `evaluation_status`
  (migration `db/init/006_honest_forecasting.sql`).
- Backtest writes naive-baseline comparison and per-pair holdout scores to
  `model_selection` and registers models in `model_registry`.
- `/api/v1/commodities` queried non-existent columns — fixed.
- Scheduler re-enabled inside docker-compose (`restart: unless-stopped`,
  heartbeat healthcheck, logs to a volume); backup.sh upgraded to verified
  dumps with 7-daily/4-weekly/3-monthly retention; `restore.sh` added.
- Live monitoring: `market_intel.forecast_actuals` (007), daily
  `scripts/evaluate_live.py`, `GET /api/v1/accuracy/summary`.
- Data quality: `scripts/data_quality.py` + `market_intel.pipeline_alerts`;
  gap report `scripts/sql/gap_report.sql`.
- `python-multipart` installed and added to requirements; test_phase_b
  schema mismatch fixed (was inserting into non-existent columns).

Investigated
- Apr–Nov 2026 data gap: upstream HF dump ends 2026-04-21; missing dates do
  not exist in any source and cannot be backfilled. Documented in
  data_quality_runbook.md; flagged by data_quality.py.

Deprecated / removed
- The "437 of 700 pairs at 4.68%" headline: not reproducible under the
  current evaluation system; replaced by held-out numbers in PLAN.md.

## 2026-11-20 — FPI-003 (previous)

Honest scoring groundwork: held-out fold in model_selection, job_alerts,
/admin/health, backups, compose restart policies.
