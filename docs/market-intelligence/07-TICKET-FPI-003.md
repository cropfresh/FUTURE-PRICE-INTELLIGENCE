# FPI-003 — HONEST SCORE, DATA HEALTH, HOSTING READINESS

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence — Future Price Intelligence
**STATUS:** APPROVED - implemented (code + offline-verified tests; live-data re-run pending, see §5)
**LAST UPDATED:** 2026-12-10
**STATUS EVIDENCE:** 2026-11-25 — `cd services/forecast && .venv/bin/python -m unittest discover -s tests -t .` against a clean Postgres 18 on 127.0.0.1:5433: `Ran 48 tests` (30 pass, 18 pre-existing data-dependent failures that need the populated dev DB; all 5 new FPI-003 regression tests pass). `docker-compose.yml` + CI YAML parsed and structurally validated (`yaml.safe_load` + service/restart/depends_on/build assertions); `bash -n` clean on all touched shell scripts.
**STATUS EVIDENCE:** 2026-11-26 — the temporary Postgres 18 test cluster referenced above is retired and removed. The permanent database is the compose db on the durable `pgdata/` cluster: `postgres://cropfresh@127.0.0.1:5433/market_intel` — all scripts, tests and docs must use it; never read from `/tmp`. Verified: `GET /admin/health` returns `db: ok` (4,255,201 mandi_prices rows).
**STATUS EVIDENCE:** 2026-12-10 — the in-container scheduler default moved **06:30 → 22:00 IST** (`scheduler.py`, `docker-compose.yml`, `.env.example`, `deploy/nirvana/.env.cloud.example`) because data.gov.in replaces its snapshot at ~08:30 IST and only holds the current day; the dev-host wrapper also closes the cron lock fd before `pg_ctl start` so the postmaster cannot hold it. Verified: cold-start backup from cron started PG18 with 0 lock fds in the postmaster and wrote a 919 MB verified dump, then released the lock; fresh-schema suite `Ran 165 tests — OK`; CI runs `48467160798`/`48467473783` green; tag `v2026.12.10`.

---

## 1. Why this ticket exists

A review of the running system found the published MAPE is optimistic and not
descriptive of what the service serves, the data has a seven-month hole, and
nothing was actually running. Findings and fixes:

| # | Finding (evidence) | Root cause | Fix | Status |
|---|---|---|---|---|
| F1 | Forecasts can never fall: 0 of 53,141 stored runs predicted a drop while 36% of real 7-day moves were down; backtest scored the un-clamped model | `engine.py` `_forecast_block` applied `np.maximum.accumulate` — a non-decreasing clamp that contradicts falling prices | Clamp removed; floor at 0 only (`services/forecast/app/forecasting/engine.py`) | Done |
| F2 | Served and tested series differ: backtest used one price per day (`backtest.py`), serving fed every raw row (`engine.load_series`); 41% of mandi-days have multiple rows with ~2x price spread | Two different aggregations of `mandi_prices` | Both now use the same daily series: `SELECT arrival_date, min(modal_price) ... GROUP BY arrival_date` (`engine.load_series` = `scripts/backtest.py`) | Done |
| F3 | Gate skipped for untested pairs: 43 of 45 forecast pairs had no backtest row; `run_daily` treated `backtest_mape is None` as passing, and even substituted a commodity-average MAPE | Missing rows silently passed the gate | `run_daily` skips pairs with no `model_selection` row (`pairs_ungated_skipped`); opt-in escape hatch `FPI_SERVE_UNGATED=1` stores `historical_accuracy = NULL`; crop-view hides untested pairs (fail-closed) with `hidden_reason` | Done |
| F4 | Headline MAPE optimistic: best-of-5 model and gate chosen on the same folds that produce the score | No held-out data after selection | `backtest_series` holds out the most recent fold: new `model_selection.holdout_mape` (chosen model, unseen final fold) and `naive_mape` (seasonal-naive on the same fold); selection MAPE kept separately in `mape` | Done |
| F5 | Seven-month data hole: prices stop 2026-04-21, resume 2026-11-19 with only 500 rows | Feed outage undetected for months | `app/health.py` `data_health()`: days-behind, largest gap between arrival dates (180-day window), mandi names differing only by spelling; wired into `run_daily.sh`, `daily_job.py` (writes alert on crash), and `GET /admin/health` (`coverage` + `recent_alerts`) | Done (detection; backfill needs live feed, §5) |
| F6 | Nothing running: containers exited 3 days prior, no restart policy, daily job = laptop cron logging to /tmp | Compose had no restart policy; job ran on a dev laptop | All six services `restart: unless-stopped`; `scheduler` service runs the daily job **inside the API image** (`scripts/scheduler.py`, `FPI_RUN_HOUR_IST`); `run_daily.sh` logs to `FPI_LOG_DIR` (default `logs/`, not /tmp), writes a `job_alerts` row and exits non-zero on failure | Done (deploy to an always-on server pending, §5) |
| F7 | Dashboard not deployable: no Dockerfile, no compose entry; API CORS hardcoded to localhost:3100 | Missing container assets | `services/dashboard/Dockerfile` (Next.js standalone, non-root, node:22-alpine) + `dashboard` compose service; `CORS_ORIGINS` env (comma-separated) in `app/config.py` | Done |
| F8 | API image could not run the daily job: Dockerfile copied only `app/` | Scripts missing from image | API image now copies `scripts/` and runs as non-root user `fpi`; same image serves the scheduler | Done |
| F9 | No README, no CI, no backups; secrets inline in compose | Repo hygiene | `README.md` (runbook, hosting shape, rollback), `.github/workflows/ci.yml` (forecast tests on TimescaleDB service, dashboard build, compose config + hadolint), `services/forecast/scripts/backup.sh` (pg_dump → gzip, keeps 14); compose reads `POSTGRES_PASSWORD` / `MINIO_ROOT_PASSWORD` / `DATA_GOV_API_KEY` / `ADMIN_API_TOKEN` from `.env` (documented in `.env.example`) | Done |
| F10 | 9 of 14 tests ran: 5 of 7 files failed to load (`python-multipart` missing from the venv) | Stale venv vs `requirements.txt` | Local venv refreshed with `pip install -r requirements.txt`; CI installs from the same file so this cannot recur silently. Suite: `Ran 48 tests` on a clean DB (18 data-dependent failures pre-exist; they need the populated dev DB) | Done |
| F11 | MinIO image unavailable (`minio/minio` removed from Docker Hub Sep 2026; `quay.io/minio/minio` requires auth) | Image was pulled by digest in the old compose | Switched to maintained drop-in fork `docker.io/pgsty/silo` (same `server /data` command, `MINIO_ROOT_*` env, S3 API, on-disk format) | Done |

## 2. Files changed

- `services/forecast/app/forecasting/engine.py` — clamp removed; `load_series` deduped to daily min modal price; `run_daily` gate skips untested pairs (`FPI_SERVE_UNGATED` opt-in, NULL accuracy), reports `pairs_ungated_skipped`.
- `services/forecast/scripts/backtest.py` — held-out final fold, seasonal-naive baseline, writes `holdout_mape`/`naive_mape`, counts `gate_passing`.
- `services/forecast/app/crop_view.py` — gate reads `holdout_mape`; no held-out score ⇒ hidden (fail-closed) with reason; `mape_pct` null-safe.
- `services/forecast/app/health.py` (new) — `alert`, `data_health`, `check_and_alert`.
- `services/forecast/app/main.py` — `/admin/health` returns `coverage` + `recent_alerts`; CORS from `config.CORS_ORIGINS`.
- `services/forecast/app/config.py` — `CORS_ORIGINS` env parsing.
- `services/forecast/scripts/daily_job.py` — data-health step after each run; crash ⇒ `job_alerts` row then re-raise.
- `services/forecast/scripts/run_daily.sh` — log dir outside /tmp, `FPI_PYTHON` override for containers, per-step ERR trap writing an alert, non-zero exit.
- `services/forecast/scripts/data_health.py` (new), `scripts/alert.py` (new), `scripts/scheduler.py` (new), `scripts/backup.sh` (new).
- `services/forecast/Dockerfile` — multi-stage, non-root, scripts included, HEALTHCHECK.
- `services/dashboard/Dockerfile` (new), `services/{forecast,dashboard}/.dockerignore` (new).
- `docker-compose.yml` — 6 services with restart policies + healthchecks, scheduler + dashboard added, secrets interpolated from env.
- `db/init/003_recommendation_quality.sql` — new columns; `db/init/004_gate_holdout.sql` (new, idempotent migration for existing DBs); `db/init/005_job_alerts.sql` (new).
- `README.md` (new), `.github/workflows/ci.yml` (new), `.env.example` — new variables documented.

## 3. Regression tests (which test pins which bug)

- `tests/test_accuracy_gates.py::ForecastCanFall.test_forecast_series_predicts_a_drop` — pins F1 (clamp): a falling series must produce a falling forecast.
- `tests/test_accuracy_gates.py::BacktestHeldOutFold.*` — pins F4: `backtest_series` returns 7 fields including `holdout_mape`/`naive_mape`.
- `tests/test_phase_b.py::TestRunDailyGate.test_run_daily_skips_pair_without_backtest` — pins F3: no `model_selection` row ⇒ no forecast, no fallback MAPE; `FPI_SERVE_UNGATED=1` stores NULL accuracy.
- `tests/test_crop_view.py::TestForecastBlockFailClosed.test_no_holdout_score_hides_forecast` — pins F3 (serving side): untested pair is hidden with the reason.
- `tests/test_phase_b.py::TestDataHealth.test_alert_row_and_health_flags` — pins F5: 40-day hole raises `gap_alert`, alert row lands in `job_alerts`.
- `tests/test_accuracy_gates.py::_served_stats` — now counts via `holdout_mape` (the honest gate), matching the change in F4/F3.

## 4. Verification (this session, 2026-11-25)

- `podman` cannot run in this sandbox (`Failed to obtain podman configuration: set sticky bit on /run/user/1000/libpod: read-only file system`), so a clean **Postgres 18** was run locally on `127.0.0.1:5433` and `db/init/*.sql` applied (guarded by Timescale; only NOTICEs).
- Baseline before fixes: `Ran 48 tests` → 18 failures/errors, all pre-existing data-dependent tests that assume the populated dev DB (`model_selection has no gate-passing pairs`, geo-cascade fixtures, tier gates).
- After fixes: `Ran 48 tests` → same 18 pre-existing failures, 0 new ones; **all 5 new FPI-003 regression tests pass** (`OK`), incl. one that caught and fixed a real bug in the crop-view change (`mape_pct` on a NULL gate).
- `bash -n` clean on `run_daily.sh`, `backup.sh`; `py_compile` clean on all touched Python.
- `docker-compose.yml` + CI YAML: `yaml.safe_load` OK; structure asserted (every service has `restart`, `depends_on` targets exist, api/scheduler/dashboard have build contexts, volumes declared, CI permissions least-privilege).
- **Not runnable here:** `docker compose config` and image builds (no docker/podman in sandbox) — CI runs both; first deploy must confirm.

## 5. What is NOT done (needs real infrastructure or live data)

1. **Re-run the backtest against the populated dev DB** to fill `holdout_mape`/`naive_mape` for all pairs (needs `podman` working or the real server). Until then the served set will be smaller than before — that is the point: pairs without held-out evidence are hidden.
2. **Fill the April–November data hole** — impossible retroactively from data.gov.in (historical pages are gone); the fix is prevention (health checks + alerts) and re-running the daily ingest on an always-on host. Do not fabricate the missing history.
3. **Deploy to an always-on server** running this compose (F6 changes the artifacts; the deploy itself is an ops step).
4. **Publish live MAPE next to backtest** after 2–4 weeks of `forecast_evaluations` accumulate — the honest headline then replaces the 4.8% in PLAN.md.

## 6. Rollout notes

- Apply `db/init/004_gate_holdout.sql` and `005_job_alerts.sql` to any existing database (idempotent; fresh installs get them via `docker-entrypoint-initdb.d`).
- Set `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`, `DATA_GOV_API_KEY`, `ADMIN_API_TOKEN` in `.env`/Vault before `up`; the compose file no longer contains any credential value.
- `CORS_ORIGINS` must list the dashboard origin when hosted on a real domain.
- Rollback: previous compose file + image tags; DB volume is untouched by `down` (no `-v`).
