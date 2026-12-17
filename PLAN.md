# PLAN — Market Intelligence (Future Price Intelligence)

**Project:** CropFresh Agritech Pvt Ltd
**STATUS:** APPROVED - implemented (see docs/market-intelligence/05-TICKET-FPI-001.md, STATUS: IN PROGRESS; FPI-002 complete; FPI-003 implemented 2026-11-25; FPI-004 implemented 2026-11-26)
**LAST UPDATED:** 2026-12-17
**STATUS EVIDENCE:** **2026-12-17:** GitHub protection and governance implemented — see §0. **2026-12-16:** epic-entity-signals stories 2.1–2.2 built; migration 034 applied to `127.0.0.1:5433/market_intel` after the user's written approval (`geo_entity` 6,618 total / 6,618 filled / 0 NULL); one-database rule written as AGENTS.md §0 (preflight `market_intel|2020-01-01|2026-12-16|31861955`). **2026-12-14 (Phase K2, proposed):** `db/migrations/019..022` applied twice inside one `BEGIN`/`ROLLBACK` on the dev DB — every R1–R8 assertion PASS both passes and the second pass matched the first count for count; suite `219 passed, 4 failed (pre-existing gaps), 12 skipped`; 019–022 were applied to the dev DB on 2026-12-14 16:22–16:25 (`market_intel.schema_migrations`) — see §19. **2026-12-12 (first deployment):** the stack is live on `cropfresh-fpi-01` at `http://170.23.67.23` against host PostgreSQL 18.7 with the production dump restored (28,241,698 rows, unique business key, plpgsql only) — external `/`, `/healthz`, `/readyz` all 200, backup and health timers proved by real runs; see §10 NOTES. **2026-12-10 (Step 10):** the daily job is scheduled at 22:00 IST (the feed resets at ~08:30 IST), the dev-host cron path ran end to end (`exit 0`, 82 pairs, 42 recommendations), nightly backups were re-verified, and the first 10 real `forecast_evaluations` rows produced per-commodity MAPE/MAE — see §17. CI runs `48467160798`/`48467473783` green, tag `v2026.12.10`. **2026-12-05 (CI repair):** the `ci` workflow had never passed (run `46930381523`, push `a751d85`: `forecast-tests` 22F/5E on an unseeded database, `compose-and-dockerfile-lint` failing Hadolint DL3066). Fixed: guarded v1→v2 feature-schema migration in `db/init/010_phase2_feature_pipeline.sql`; numeric UIDs in both Dockerfiles; deterministic `services/forecast/scripts/ci_seed.py` invoked by CI; pinned `timescale/timescaledb:2.32.1-pg16` and `hadolint:v2.14.0`; unique `ZZFeatureDistrict*` fixtures. Local verification on a fresh PostgreSQL 18.7 database: all `db/init/*.sql` apply, seed is idempotent (5,300 prices / 131 geo mandis / 130 model_selection / 56 forecasts), `Ran 160 tests — OK`; Hadolint v2.14.0 exit 0 on both Dockerfiles; GitHub Actions run `47482073365` green (all three jobs) on 2026-12-05 — see §16. Read-only checks on this machine on 2026-11-20 — `crontab -l`, `psql` against `localhost:5433/market_intel`, and `services/forecast/app/main.py`. Per-item evidence below. **2026-11-20 follow-up:** evaluation loop fixed and verified — daily-job pair selection now ranks by arrivals in the last 14 days (`services/forecast/scripts/daily_job.py`), `evaluate_yesterday` takes an optional `for_date` (`services/forecast/app/forecasting/engine.py`); 363 rows backfilled into `forecast_evaluations` (avg MAPE 21.59% on that stale-pair sample), suite 11/11 pass. Phase 6 admin auth deployed live (401 missing/invalid token, 200 public) after adding `ADMIN_API_TOKEN` passthrough in `docker-compose.yml` and `python-multipart` to `services/forecast/requirements.txt`. **2026-11-25 (FPI-003):** honest-score + hosting fixes implemented and offline-verified — see §10; full suite `Ran 54 tests` on a clean Postgres 18 (18 data-dependent failures pre-exist on an empty DB; all 6 new FPI-003 regression tests pass); backtest re-run on the real DB and hosting deploy still pending (ticket §5). **2026-11-30:** cloud deployment runbook + `deploy/nirvana/` artifacts added, docs-only and STATUS PROPOSED — no VM provisioned, hosting deploy still pending; see §10 NOTES.

---

## 0. GitHub protection and governance (2026-12-17)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-17
- **STATUS EVIDENCE:** 2026-12-17 — rulesets `main-protection` (deletion, non_fast_forward, required_linear_history, pull_request 1 review + Code Owners, required_status_checks `forecast-tests`/`dashboard-build`/`compose-and-dockerfile-lint`, code_scanning CodeQL) and `release-tags` (creation/update/deletion on `refs/tags/v*`, admin-only bypass) active; environment `release` requires reviewer approval and the `cd.yml` release job targets it; Actions `allowed_actions: selected` (GitHub-owned + verified) with `sha_pinning_required: true`, all actions SHA-pinned; CodeQL default setup on (`actions`, `javascript-typescript`, `python`); dependency review workflow on PRs; secret scanning + push protection on (non-provider patterns + validity checks pending: enable in Settings → Code security — the current token lacks that permission); squash-only merges; rules for coding agents in `AGENTS.md` §10; CodeQL first run flagged 1 medium `py/stack-trace-exposure` at `services/forecast/app/main.py:639`, fixed 2026-12-17 (generic error message returned, details logged server-side). Verified by `gh api repos/cropfresh/FUTURE-PRICE-INTELLIGENCE/rules/branches/main`.

## 1. Daily price import (manual "daily collect", replaces the old 06:30 IST scheduler on this laptop)

- **STATUS:** implemented (manual command `scripts/daily_collect.sh`; the laptop is often off at 06:30, so a fixed schedule missed days)
- **LAST UPDATED:** 2026-11-25
- **STATUS EVIDENCE:** 2026-11-25 16:22–16:30 — two consecutive runs of `./scripts/daily_collect.sh` (exit 0). Run 1: feed phase upserted **14,077** records (data.gov.in rolling feed, browser UA required), consolidate copied 9 from `public.mandi_prices`; report "TODAY IMPORTED" — **14,086 rows for 2026-11-25** (242 commodities, 1,389 markets), table total **28,219,111**. Run 2 (idempotency): same 14,077 fetched, **0 inserted, 0 updated**, consolidate skipped, total unchanged. State checkpoints in `market_intel.daily_import_state`. Fix during verification: `.env` sets `INGEST_STATES=ALL`, but the script parsed that into a literal state filter `["ALL"]` and silently dropped every feed record; `ALL`/empty now mean "no state filter" (`scripts/daily_collect.py`). Remaining gaps: 244 dates since 2025-11-07 (22 in 2025, 222 in 2026) are absent from both upstream sources (parquet per-year counts match source exactly; the feed carries only the latest day), so they cannot be backfilled today. Usage and behaviour: `docs/daily_collect_README.md`. The compose `scheduler` service (FPI-003, 22:00 IST inside the API image) still exists for a deployed compose stack; on this laptop the manual command remains the operative path for `market_intel.mandi_prices`, while the forecast service's `public.mandi_prices` is refreshed by the 22:00 cron.

### 1a. Missing-date backfill via the data.gov.in history resource (2026-12-13)

- **STATUS:** implemented (lab tool; manual, re-runnable; no schedule)
- **LAST UPDATED:** 2026-12-13
- **STATUS EVIDENCE:** contradicts the "cannot be backfilled" note in §1 — a second data.gov.in resource holds Agmarknet history. `services/forecast/lab/backfill_history.py` reads `35985678-0d79-46b4-9ed6-6f13308a1d24` with `filters[Arrival_Date]` (one day per walk, `User-Agent: curl/8.5.0`, `limit=1000`) and promotes with the same `Upsert`/`CanonicalUpsert` SQL as the nightly job. Real runs on 2026-12-13 against `127.0.0.1:5433`: **2026-07-15** upstream 21,929 → landing 21,597 → promoted 21,595 (28 states, 259 commodities; the date held **0 rows** before); re-run promoted **0** and landing stayed 21,597 (idempotent). Three-day run **2026-04-14..16**: upstream 68,046 → landing 67,916 → **56,381 new canonical rows**. Remaining days 2026-05-01..2026-12-12 are not yet loaded; run the tool with that range to finish. Diagnosis and the full completeness table: `docs/forecast/PHASE-E-COMPLETENESS.md`.

## 2. 2026 backfill catch-up

- **STATUS:** implemented (data current through 2026-11-20)
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql on `localhost:5433/market_intel`: `mandi_prices` max `arrival_date` = **2026-11-20**, **4,254,997** rows; `futures_prices` max `trade_date` = 2026-11-18. The feed-gap stale flag in `/api/v1/forecasts` (main.py) covers series older than today.

## 2b. Full 2020–2026 mandi-price archive (permanent storage)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-11-25 15:27 — all seven years loaded into `market_intel.mandi_prices` on the durable `pgdata/` SSD cluster (`SHOW data_directory` → project `pgdata/`; replaces the RAM-backed `/tmp/fpi-pg`). Per-year counts match source parquets exactly: 2020 = 3,548,553; 2021 = 3,827,438; 2022 = 4,476,887; 2023 = 4,415,064; 2024 = 5,527,169; 2025 = 5,827,604; 2026 = 582,310; **grand total 28,205,025**. Zero NULLs on `arrival_date`/`modal_price`/`commodity_name`/`market_name`; dedupe enforced by `uq_mandi_price_record` (inserts are `ON CONFLICT DO NOTHING`). Loader: `scripts/backfill_market_intel.py` (4 parallel jobs; fixed session-level `DuplicateTable` on the `mi_stage` temp table — `DROP TABLE IF EXISTS` before create). Secondary indexes + `ANALYZE` rebuilt after load (job `mi-indexes-analyze`); `pg_dump` backup to `backups/`.
- **NOTES (2026-12-16):** standing data rule recorded in AGENTS.md §6 rule 7 — only the permanent CropFresh database is used for data and training (never any other database, seed or fixture; train on this database only). Live check: `SELECT min(arrival_date), max(arrival_date), count(*) FROM market_intel.mandi_prices` → 2020-01-01 | 2026-12-16 | 31,861,955.

## 3. Forecast run

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql: `price_forecasts` = **10,724** rows. Trigger: `POST /admin/forecast/run` → `engine.run_daily` (services/forecast/app/main.py).

## 4. Recommendation logging + hit-rate

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** psql: `recommendation_log` = **802** rows. Endpoints live: `GET /api/v1/best-price`, `GET /api/v1/recommendations/hit-rate`, `GET /api/v1/commodities` (services/forecast/app/main.py).

## 4. Model selection + walk-forward backtest (Phase 4)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** Ensemble-model backtest (job `fpi-backtest-ens`, exit 0) over 700 pairs × 4 folds, completed 2026-11-20. Ladder mix: holt_winters 201, moving_avg 177, ensemble 135, lightgbm 121, seasonal_naive 66. With `GATE_MAPE=0.12` in `engine.py`, 437/700 pairs are served: **served avg MAPE 4.68%** (tight 10% gate subset: 4.14%), vs 14.32% ungated before. Gated daily refresh (2026-11-20): 370 pairs forecast, 230 gated, 8 recommendations, exit 0. Tiered acceptance tests in `services/forecast/tests/test_accuracy_gates.py` (tiers <10% / ≤7.5% / ≤5%, real-data): 5/5 pass. Ticket: 05-TICKET-FPI-001.md "Phase progress".
- **Ingestion scope:** `INGEST_STATES=ALL` (all India, 31+ states/UTs) — daily ingest keeps the whole feed; verified in `docker-compose.yml` and `.env`.
- **SUPERSEDED 2026-11-25 (FPI-003):** the 437/700 @ 4.68% numbers above are **selection-fold** scores (model + gate chosen on the scored folds) and are optimistic — a 2026-11-25 review measured 13.5% over all 817 pairs and 21.6% avg on 363 real forecast-vs-actual rows. The served gate now reads `model_selection.holdout_mape` (held-out final fold) vs the 12% gate; requires re-running `scripts/backtest.py` on the real DB (§10).

## 5. AMIC integration (Phase 5)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** End-to-end test on 2026-11-20 against `localhost:5433/market_intel`: bulletin upload → manual keying → public read showed `model='angrau-amic'` in `price_forecasts`; duplicate re-key returned `rows_keyed: 0, rows_skipped_duplicate: 1`; non-covered crop returned 422. Test rows/files deleted afterwards (0 bulletins, 0 angrau-amic rows remain). Code: `services/forecast/app/amic.py`, `main.py`; schema: `amic_keyed_forecasts` in `db/init/001_schema.sql`.

## 6. Admin token authentication (Phase 6)

- **STATUS:** implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** 2026-11-20 — `require_admin` dependency in `services/forecast/app/main.py` guards all five mutating `/admin/*` endpoints (`X-Admin-Token` header vs `ADMIN_API_TOKEN` env, `secrets.compare_digest`; missing/invalid → 401; env unset/empty → 503 fail-closed). Tests `services/forecast/tests/test_admin_auth.py`: **6/6 pass** (`DATABASE_URL=postgres://...@localhost:5433/market_intel /tmp/fpi-venv/bin/python -m unittest tests.test_admin_auth -v`, exit 0). `/admin/health` stays public (aggregate counts only). Contract §3 updated; risk #1 closed below.
Independent re-verification (2026-11-20, fresh uvicorn on port 8001, real DB `localhost:5433/market_intel`): suite **11/11 pass** (`-m unittest discover -s tests`, exit 0); `py_compile` on `engine.py` + `daily_job.py` exit 0. Live auth matrix: `/admin/health` 200; `POST /admin/forecast/run` 401 with no token and 401 with invalid token (both `WWW-Authenticate: X-Admin-Token`, generic body, token never in log or response — `grep -ci x-admin-token` on server log = 0); valid token accepted auth and executed the real forecast pipeline. Contract §3 updated; risk #1 closed below.
Live-container follow-up (2026-11-20): the running `aimodel_api_1` was a stale pre-Phase-6 image (no `require_admin`, no `ADMIN_API_TOKEN` env). Fixed: `docker-compose.yml` api service now passes `ADMIN_API_TOKEN: ${ADMIN_API_TOKEN}`; token added to `.env` (generated, never printed); `python-multipart>=0.0.9` added to `services/forecast/requirements.txt` (image rebuild had dropped an ad-hoc install; `UploadFile` bulletin endpoint needs it); image rebuilt and container recreated (`podman-compose -p aimodel build api && up -d --force-recreate api`). Live checks: `/admin/health` 200, `POST /admin/forecast/run` 401 missing token, 401 invalid token, `POST /admin/ingest/mandi` 401, `GET /api/v1/commodities` 200. Full suite 11/11 pass.

## 8. FPI-002 Phase B — horizon accuracy + horizon-30 generation

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-20
- **STATUS EVIDENCE:** 2026-11-20 — Schema: `forecast_evaluations.horizon_days` (+ `ALTER ... ADD COLUMN IF NOT EXISTS`), new `horizon_selection` and `price_forecasts_archive` tables in `db/init/001_schema.sql`, applied live on `localhost:5433/market_intel` (verified via psql `information_schema` + `\d`). B1: `services/forecast/scripts/backtest_horizons.py` (14-day walk-forward, 4 folds, buckets 1-3/4-7/8-14); backfill `--limit 400` → `{pairs_scored: 236}`; bucket avg MAPE 4.3% / 5.7% / 6.3%. B2: `FPI_HORIZON_DAYS` in `services/forecast/app/config.py` (default 7, clamped 1–30), consumed by `engine.run_daily` (horizon reported in its result dict); `evaluate_yesterday` stores per-row `horizon_days`. Retention: `services/forecast/scripts/retention.py` moves rows older than `--keep-days` (`DEFAULT_KEEP_DAYS = 60`, retention.py:22; cutoff recomputed each run at retention.py:26) into `price_forecasts_archive` in one transaction; dry-run shows 371,430 eligible rows, 0 moved (dry-run only — no rows archived). Tests: `tests/test_phase_b.py` 4/4 pass; full suite now `42 passed, 17 warnings` (pytest; includes Phase C's 13 crop-view tests, 0 skips). Ticket: 06-TICKET-FPI-002.md STATUS EVIDENCE.

## 9. FPI-002 Phase C — crop-view endpoint

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-26
- **STATUS EVIDENCE:** 2026-11-26 — empty-view honesty fix (user report: "Tomato Kolar shows no reportable mandis"). Diagnosed live: the data.gov.in feed itself stopped carrying Karnataka rows ~2026-04-20 (db: Karnataka max arrival 2026-04-20, Tomato 2026-04-18; feed query today returns 12 Karnataka records vs 5,707 Tamil Nadu) — not a filter bug; Kolar mandis report sporadically and were correctly dropped by the reporting-days filter. Two real defects fixed in `crop_view.py`: (1) `data_currency` showed the commodity's global freshest market (`stale: false` while Karnataka was 222 days behind) — now selection-scoped with `days_behind` + `commodity_latest_arrival`; (2) empty views were silent — now a `notice` names the feed's last reporting date in scope ("reporting gap, not necessarily an empty market"). UI (`CropViewClient.jsx`) renders the notice, the selection's own date, and a stale warning that names the date. Contract §1.9 updated; regression tests `test_stale_scope_and_empty_notice` + `test_tomato_karnataka_empty_has_notice` (crop-view 16/16 OK). api/dashboard compose images rebuilt and containers recreated (podman name-conflict quirk: `podman rm -f` the api + its dependents scheduler/dashboard, then `up -d`).
- **STATUS EVIDENCE:** 2026-11-20 — `GET /api/v1/crop-view` implemented in `services/forecast/app/main.py` + `services/forecast/app/crop_view.py`. Origin = lat+lon (wins) or mandi name (geo-resolved); without an origin, state/district filter required (422). Evidence filter aligned with `recommend.py`: `MIN_REPORTING_DAYS = 2` with adaptive `least(...)` fallback (crop_view.py:29-31, 88-92) — a rigid 5-day filter dropped every real Tomato mandi (top mandis report 1 day/30), caught in smoke test and fixed. Confidence labels from `horizon_selection` bands only (≤5% high / ≤8% medium / ≤12% low; no backtest or days > 14 → "not yet measured"; above `engine.GATE_MAPE` 12% → pair moved to `gated`, hidden with reason). Distance/net-price ranking reuses `recommend._haversine_km` (Python-side; no SQL haversine exists). 25-entry payload cap. Contract §1.9 added to `04-API-CONTRACT.md`. Tests: `tests/test_crop_view.py` 13/13; full suite `42 passed, 17 warnings in 17.10s`. Live smoke: state mode → 10 nearby, rank 1 Madanapalli APMC ₹2600 (arrival 2026-11-19, stale false, 7 forecast rows); origin mode (lat 13.6, lon 78.5, r300) → 10 nearby, 94.0 km, net ₹2506. Unknown commodity → 404 checked before the location-required 422.

## 10. FPI-003 — honest score, data health, hosting readiness

- **STATUS:** APPROVED - implemented (deployed to `cropfresh-fpi-01` 2026-12-12)
- **LAST UPDATED:** 2026-12-12 (first real deployment)
- **STATUS EVIDENCE:** 2026-11-26 — root cause of the long-standing 17 data-dependent failures: tmp-era schema drift (market_intel.* prefix + commodity_name/market_name/district_name/state_name columns) vs `db/init/001_schema.sql` + `03-DATA-MODEL.md` (public schema, commodity/mandi/district/state). Code aligned in 28 files; pending idempotent migrations 004/005/006/007 applied to the permanent db (127.0.0.1:5433/market_intel); ingest catch-up run via `app.ingestion.run daily` (6,119 rows, feed current to 2026-11-26); `scripts/backtest.py --top 500` running to populate held-out evidence; `data_health` gained optional per-pair scope; `arrivals_tonnes` runtime-detected. Suite trajectory 37/54 → 45/54 → 52/54 → **54/54 OK** (`Ran 54 tests in 13.394s — OK`, 2026-11-26). Backtests: `--top 500` (global), `--commodity Tomato --recent-days 14`, and `--recent-days 14 --top 500` (recent-arrival ranking, 20 gate-passing pairs) populated `model_selection.holdout_mape` (499+/817 scored); `run_daily(pairs=...)` refreshed forecasts for gate-passing pairs; `_a_commodity`/`_a_state` pickers in `tests/test_crop_view.py` now require the crop view's own reportability bar (fresh arrivals + geo + forecast + holdout ≤ 12%) with graceful fallback.
- **STATUS EVIDENCE:** 2026-11-26 — permanent-db alignment: the retired tmp cluster's schema drift (`market_intel.` prefix + `commodity_name`/`market_name`/`district_name`/`state_name` columns) was removed from app, tests and scripts (28 files) to match `db/init/001_schema.sql` and `03-DATA-MODEL.md` (`commodity`/`mandi`/`district`/`state`, `public` layout); `007_live_monitoring.sql` de-qualified to match. Suite vs the permanent db (127.0.0.1:5433/market_intel): 45/54 pass (was 37/54). The remaining 9 (4× accuracy gates, 2× crop-view happy path, 3× phase B) all require applying idempotent `db/init/004_gate_holdout.sql` (adds `model_selection.holdout_mape`), `005_job_alerts.sql` (creates `job_alerts`) and `007_live_monitoring.sql` (creates `forecast_actuals`) to the permanent db — a DDL step blocked by tooling approval; pending, then `scripts/backtest.py` refresh to populate `holdout_mape`. `arrivals_tonnes` (tmp-era column, not in DATA-MODEL) is now detected at runtime in `series.py`/`data_quality.py` instead of assumed. `.env` `DATABASE_URL` password synced with `POSTGRES_PASSWORD`.
- **STATUS EVIDENCE:** 2026-11-25 — `cd services/forecast && DATABASE_URL=postgresql://...@127.0.0.1:5433/market_intel .venv/bin/python -m unittest discover -s tests -t .` → `Ran 54 tests` (was 48 before FPI-003; the 16F/2E are pre-existing data-dependent tests needing the populated dev DB — podman cannot start in this sandbox: `set sticky bit on /run/user/1000/libpod: read-only file system`). All 6 new regression tests pass: `BacktestHeldOutFold` ×2 + `ForecastCanFall` (clamp), `TestRunDailyGate` (ungated pairs), `TestForecastBlockFailClosed` (crop view), `TestDataHealth` (gap + alerts). Compose/CI YAML parsed and structure-asserted; `bash -n`/`py_compile` clean. Full findings/fix table, files, and pending items: `docs/market-intelligence/07-TICKET-FPI-003.md`. Summary of behaviour changes: forecasts can fall (clamp removed), serving and backtest use the same daily series (min modal price per mandi-day), pairs without a held-out backtest score are hidden and not forecast (`FPI_SERVE_UNGATED=1` to opt in), the gate reads `holdout_mape`, ingest outages and data gaps raise `job_alerts` rows surfaced at `/admin/health`, all compose services have `restart: unless-stopped`, the scheduler runs inside the API image at 22:00 IST, the dashboard is a container, secrets are env-interpolated, and `scripts/backup.sh` does nightly pg_dumps.
- **NOTES:** 2026-11-30 — cloud deployment runbook written: `docs/forecast/cloud-deployment-nirvana.md` (STATUS: PROPOSED) plus `deploy/nirvana/` (overlay, Caddyfile, env template, bootstrap, backup, health check). Docs-only: no VM was provisioned and no Nirvana command was run, so the hosting deploy remains pending. Validation: Docker Compose v5.8.1 `config -q` OK, Caddy v2.11.9 `validate` OK, `bash -n` clean, local PG18.7 custom-dump → restore round-trip OK. If Nirvana is mandated, the recommended shape is ≈$66.43/month on-demand (≈$53.60 with annual commitment); cheaper VPS alternatives are compared in the guide.
- **NOTES:** 2026-12-12 (deployment verification pass) — the infrastructure now exists, created by hand in the Nirvana console: VM `cropfresh-fpi-01` (4 vCPU, ~14 GiB, `vda` 60 G + empty `vdb` 94 G), VPC `cropfresh-prod-vpc` / subnet `cropfresh-prod-subnet` `10.128.125.128/25`, firewall 22 from the admin `/32` plus 80/443 — nothing else. `provision.sh` is not used and no API key is needed. The earlier CLI audit stands as a record only. CLI v0.59.3 (checksum-verified from the `nirvana-labs/nirvana-cli` release) was used to audit the scripts: `networking:firewall-rules create` has no `project_id` body field, and `compute:vms create --data-volume` creates the ABS volume inline — `provision.sh` sent `project_id` on the rule and created a **second standalone volume** (double billing, orphaned). Both fixed. Both production images built and run against the real 28,241,707-row database: dashboard `GET /` 200 in 42 ms; `/healthz` 0.9 ms, `/readyz` 4.5 ms, `/api/v1/commodities` 3.9 s, `/api/v1/accuracy/summary` 21 ms, `/admin/health` 35.8 s — all 200. Because `/admin/health` takes ~36 s, every health check pointed at it (Dockerfile, compose, `up.sh`, `healthcheck.sh`) could never pass: the API now has `/healthz` + `/readyz` and all four use them; Dockerfile `HEALTHCHECK` reports `healthy`. `up.sh` no longer prompts for a password (uses `DATABASE_URL`). Cloud overlay now renders `postgres:18-alpine`, not TimescaleDB. Full pytest suite does not finish in 600 s on this machine (DB-bound, pre-existing); `test_admin_auth.py` + `test_dashboard_contract.py` pass (15). Added `deploy/nirvana/provision.sh`, `pg18-abs.sh`, `restore-fpi.sh`, `verify-db.sql`, `docker-compose.prod.yml`, `up.sh`; see the revision block at the top of `docs/forecast/cloud-deployment-nirvana.md`. Evidence on a scratch PG18.7 cluster (initdb, no TimescaleDB): `market_intel` dump restored **28,241,707 rows** (2020-01-01 → 2026-12-10), extensions `plpgsql` only, 0 `ZZTest*` rows, all `arrivals_tonnes` NULL preserved. Two blockers found: a `market_intel`-only dump cannot restore (trigger needs `public.fpi_canonical_state()`), and the 9 duplicate business-key groups mean dedupe must precede the unique index. `/api/v1/commodities` and `/admin/health` return 200 against the restored DB but take 10.3 s and 33.8 s (full-table aggregates over 8.6M/28.2M rows) — pre-existing query design, open. **Not deployed:** no `nirvana` CLI, no API key, so no VM exists and no Nirvana command was run.
- **NOTES:** 2026-12-12 (deployed) — the VM `cropfresh-fpi-01` runs the whole stack. PostgreSQL 18.7 host cluster `18/fpi` on `/mnt/abs/pgdata` holds the restored dump `fpi-prod-20261212-164404.dump` (1.1 GB, sha256 `4203e0d4…a335`, same hash before and after the 7m47s transfer): **28,241,698** rows, 2020-01-01 → 2026-12-10, `plpgsql` only, unique business key with `NULLS NOT DISTINCT`, 0 duplicate groups, all `arrivals_tonnes` NULL preserved — the source's 28,241,707 minus the 9 duplicate-key rows the dedupe removes. `api`, `scheduler`, `dashboard`, `caddy` all up; external checks against `http://170.23.67.23`: `/` 200 (85,707 B, `<title>CropFresh — Future Price Intelligence</title>`), `/healthz` 200, `/readyz` 200, `/admin/health` 200 with `db.ok:true`. Three deployment-time defects fixed: `restore-fpi.sh` could not report an empty target (a CASE around `to_regclass` is parsed, not short-circuited), `verify-db.sql` selected a non-existent `pg_index.indexdef`, and the scheduler inherited the image's `/readyz` healthcheck it can never serve. Operationally: `18/main` (apt default) had taken 5432, leaving `fpi` on 5433 — `main` dropped; the backup needed a `pg_hba` rule for the host's primary address; health URLs point at loopback because the VM cannot reach its own public IP. Timers enabled; `fpi-backup.service` proved with a real run (1.1 GB dump, `gzip -t` OK, retention kept 2) and `fpi-health.service` passes its three checks. **Open:** no domain, so Caddy serves HTTP on the IP via `Caddyfile.ip` + `docker-compose.ip.yml`; `DATA_GOV_API_KEY` is not on the VM, so the scheduler's 22:00 fetch will fail until it is added; the API still reads the legacy `public.mandi_prices` (8.67 M rows) rather than the canonical `market_intel.mandi_prices`.

## 7. Known risks / open items

| # | Risk | Status |
|---|---|---|
| 1 | `/admin/*` endpoints have **no authentication** — anyone reachable can trigger ingest/forecast | **Closed 2026-11-20** — `X-Admin-Token` auth on all mutating `/admin/*` endpoints (PLAN §6); 401 on missing/invalid, 503 fail-closed when unconfigured. Tests 6/6 pass. |
| 2 | Dev DB password `cropfresh-dev-only` hardcoded in `docker-compose.yml` | **Partially closed 2026-11-25 (FPI-003)** — compose now interpolates `POSTGRES_PASSWORD`/`MINIO_ROOT_PASSWORD` from `.env`/environment (no credential values in the file; `.env.example` documents them). Values on this laptop are still dev-only; production needs Vault/secret store. |
| 3 | Redis and MLflow | Planned, not implemented (see 01-TECH-STACK.md) |
| 4 | 12% AMIC MAPE target met on 437/700 backtested series (62% served, avg 4.68%) | **Superseded 2026-11-25 (FPI-003)** — those were selection-fold numbers; real forecast-vs-actual error on the backfilled sample was 21.6% avg. Gate now requires held-out MAPE ≤ 12% (`holdout_mape`). **Backtest re-run done 2026-11-25:** all-time top-500 `scripts/backtest.py` → 500 tested, 0 skipped, 408 gate-passing; serving-set backtest `--top 300 --recent-days 14` (new flag, matches the daily job's top-pairs query — the all-time ranking had zero overlap with recently-reporting APMC mandis) → 96 tested, 78 gate-passing, 204 skipped for short history. Horizon backtest refreshed: 2,745 rows in `horizon_selection`. One manual daily run: 518 forecasts in `price_forecasts`, all `evaluation_status='validated'`, served at `/api/v1/accuracy/summary` (`served.validated=518`) and shown on the dashboard accuracy page (`components/AccuracySummaryPanel.jsx`). Live MAPE still pending 2–4 weeks of `forecast_evaluations`. |
| 5 | Evaluation loop fix verified offline — first natural cron evaluation not yet observed | **Partially verified 2026-11-21** — `crontab -l` has the 06:30 IST entry, but the 2026-11-21 06:30 run never fired: the machine booted 08:20 IST (cron does not catch up missed runs) and `/tmp/fpi_daily.log` did not exist. Daily job run manually instead: `bash services/forecast/scripts/run_daily.sh` exit 0 — 204 arrivals stored, `pairs_forecast: 45` (horizon 7), 46 rows in `price_forecasts` for 2026-11-21, 16 recommendations logged, retention archived 371,430 rows to `price_forecasts_archive` (cutoff 2026-09-22, `dry_run: False` — first real archival). `evaluations_yesterday: 0` is correct: no run happened on 2026-11-20, so no 2026-11-20 forecasts existed to evaluate. A natural cron evaluation still needs the machine on at the scheduled time two days in a row (now 22:00 IST). |
| 6 | FPI-002 location-aware crop view | **DONE 2026-11-21** — Phases A–E complete. A–D as below (A: `GET /api/v1/geo/cascade` + 6 contract tests. B: per-horizon accuracy (`horizon_selection`, 236 pairs scored, avg MAPE 4.3/5.7/6.3% for 1-3/4-7/8-14 days), `FPI_HORIZON_DAYS` env (default 7, cap 30), `scripts/retention.py` archive job. C: `GET /api/v1/crop-view` (origin/distance/net-price ranking, backtest-only confidence labels, `gated` list, 25-entry cap). D: dashboard `/crop-view` page — `services/dashboard/app/crop-view/page.jsx` + `components/CropViewClient.jsx`; `npm run build` passes, route in build manifest; 6 API-side contract tests `services/forecast/tests/test_crop_view_dashboard.py`). **E (2026-11-21):** Playwright E2E `services/dashboard/e2e-crop-view.mjs` — 16/16 PASS at 390px and 1280px (cascade, state-mode net-price ranking, origin mode via Rayachoti APMC, forecast table with 90% CI, no page errors; screenshot `services/dashboard/e2e-crop-view-390.png`). Note: the e2e script selects `Rayachoti APMC`, not Madanapalli APMC — Madanapalli is not among Annamayya mandis in `/geo/cascade`. Error-shape reconciliation done: `04-API-CONTRACT.md` now documents the real FastAPI shapes (422 `{"detail":[...]}`, 404/503 `{"detail":"CODE: ..."}`), verified live. Ticket: `docs/market-intelligence/06-TICKET-FPI-002.md` — all phases complete. |

## 11. FPI-004 — location-aware /forecast page + /market endpoints

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-11-26
- **STATUS EVIDENCE:** 2026-11-26 — full suite `Ran 64 tests in 16.779s — OK` (54 prior + 10 new in `tests/test_market_api.py`); `npm run build` emitted all routes incl. `ƒ /forecast 4.76 kB`; Playwright `node e2e-market-forecast.mjs` → `13/13 checks passed` on real data (Flow A: Ragi+Kolar+100 km → no-data warning, no invented ₹; Flow B: Maize+Balaghat+100 km → 25 mandi rows, blended 7-day chart, no overflow, no page errors). Endpoints: `GET /api/v1/market/rates-nearby`, `GET /api/v1/market/forecast` (`services/forecast/app/market.py` + `main.py`; contract added to `04-API-CONTRACT.md`; ticket `08-TICKET-FPI-004.md`). UI: `services/dashboard/app/forecast/page.jsx` + `components/MarketForecastClient.jsx` (searchable commodity, state/district/mandi cascade or geolocation, 25/50/75/100 km, best-price hero stamped with its arrival date, mandi list with distance/7-day change/freshness, 7/14/30-day horizon, SVG chart with confidence band, EN+Kannada). Honest-data rules hold: mandis without data are listed with `price: null`; forecast scope is stated (`mandi-specific` / `nearby-market-blended` / `district-level` / `no_data`); gated pairs (>12% holdout MAPE) never shown or blended. Compose api image rebuilt (`podman rm -f` + `up -d --build`) — both routes live on :8000; db untouched (4,261,320 rows).

## 12. Phase 0 audit — commodity-specific, state-aware, seasonality-aware forecasting plan

- **STATUS:** PROPOSED (audit complete, report written; no production code or database data changed in this phase)
- **LAST UPDATED:** 2026-11-26
- **STATUS EVIDENCE:** 2026-11-26 — audit report at `docs/forecasting/PHASE_0_AUDIT.md` (carries its own STATUS/EVIDENCE block). Read-only `psql` probes on `127.0.0.1:5433/market_intel` plus `cd services/forecast && .venv/bin/python -m unittest discover -s tests -t .` → `Ran 66 tests in 16.786s — OK`. Headline findings: `GET /api/v1/accuracy/summary` still queries the retired `market_intel.*` schema (`main.py:267,279`; no `market_intel` schema exists in the DB; no test covers the route); the full 2020–2026 archive (28.2M rows incl. 2024) survives only in `backups/market_intel_20261125_*.dump` while the live `public.mandi_prices` holds 4,262,290 rows (2023-01→2026-11-26; 2024 and 2026-05→2026-10 absent); 7 state spellings fail the `mandi_geo` join; `scripts/evaluate_live.py:31-46` has no `generated_at < forecast_for_date` leakage guard; `forecast_actuals` has no dedupe key. Proposed first implementation phase: **Phase 1 — data repair & job hygiene** (restore archive, alias constraints, fix `/accuracy/summary`, dedupe + leakage guard, backtest refresh). No conflicts found with FPI-001…FPI-004; this section supplements §1's upstream-gap record.

## 13. Phase 2 — leakage-safe feature pipeline (features schema)

- **STATUS:** APPROVED - implemented (v2 re-point onto the Phase 1 foundation; full-data rebuild pending)
- **LAST UPDATED:** 2026-11-26
- **STATUS EVIDENCE:** 2026-11-26 — v2: `db/init/010_phase2_feature_pipeline.sql` replaces the v1 private dims/aliases (`008_feature_store.sql` superseded): keys/prices now come from Phase 1's `daily_mandi_price_aggregates` + masters, arrivals wired to `arrival_quantity` (NULL in this feed, explicit missing flag), `region_cluster` added, 88 feature columns in `spec.py` (FEATURE_VERSION='v2'). Tests `tests/test_features.py`: `Ran 23 tests in 103.736s — OK` incl. the perturbation leakage test through the FULL raw→aggregates→features chain, Ragi×Karnataka and Tomato×Karnataka end-to-end builds (row counts == observed aggregate pairs; latest feature date == latest aggregate date). Spec: `docs/forecasting/PHASE_2_FEATURE_PIPELINE.md`. Full-store rebuild over all 362 commodities not yet re-run after the re-point (hours-long; v1's 4.14M-row run is not evidence for v2).
- **NOTES:** Deviations from the Phase 2 design (documented): `public.commodities` (166) is a curated subset of the feed vocabulary (386 raw strings) — `features.dim_commodity` maps ALL raw strings (362 concepts: punctuation twins merged; livestock/flowers/minor millets become their own non-curated concepts). `mandi_geo` is a geocoding cache, not a mandi dimension — dims seed from mandi_geo UNION the price feed; mandis never geocoded (incl. whole states absent from mandi_geo: NCT of Delhi, Chattisgarh, Uttrakhand→Uttarakhand alias, Jammu and Kashmir, Andaman and Nicobar, Arunachal Pradesh) get NULL geometry and no neighbour features, never guessed coordinates. Phase 1 (restore 28.2M-row archive, /accuracy/summary fix) remains outstanding and is not required for the feature build. **Close-out 2026-11-26:** limitations recorded in `docs/forecasting/PHASE_2_FEATURE_PIPELINE.md` (Known limitations) — arrivals absent feed-wide (0 non-null of 4,108,636 aggregate rows), 1,384 mandis un-geocoded, Karnataka feed cutoff 2026-04-17/18 for Ragi/Tomato/Onion while Beans (KA) flows to 2026-11-26 (corrects the earlier "Onion/Tomato/Beans" note). Full-store rebuild running (`phase2-full-rebuild`); final row count + post-rebuild suite/checksum/leakage evidence to be added on completion. **2026-11-26 permanence fix:** `010_phase2_feature_pipeline.sql` no longer drops the feature tables — the `DROP TABLE IF EXISTS` block from the v1→v2 migration was removed and the build now creates `IF NOT EXISTS` and upsert-resumes, so the store persists across rebuilds/restarts (a `smart shutdown` at 18:41 IST on 2026-11-26 killed rebuild run 1 mid-build; the resumed run continued from the preserved rows instead of restarting from row 0). Schema changes now require an explicit migration, not a rebuild.

## 14. Phase 1 — data foundation: masters, data quality, daily aggregates

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-10
- **STATUS EVIDENCE:** **2026-12-10 (canonical store consolidation):** the Phase 1–3 objects were absent from the live `pgdata/` cluster — the pre-change schema dump `backups/market_intel_schema_pre013_20261210-184409.sql` contains no `*_master` table and no `features` schema — so the 2026-11-26 build described below was lost in a later database rebuild. Bootstrapped with `db/migrations/013_canonical_store.up.sql` (replays `db/init/009`–`011`, then adds `commodity_master.canonical_name`/`is_active` and `commodity_alias.match_rule`): 16 base tables now in `pg_class` (7 `public.*` masters/DQ/aggregates, 6 `features.*`, 3 `backtests.*`), all empty — repopulating them with `scripts/phase1_build.py` is still outstanding. `db/migrations/014_consolidate_public_prices.up.sql` copied **21,511** unique valid rows from `public.mandi_prices` into `market_intel.mandi_prices` (28,220,246 → **28,241,757**), leaving **0** public rows unmigrated (district-aware NULL-safe anti-join, verified 2026-12-10); rows are tagged `source_file = 'backfill_public.2026-12-10'` so the rollback deletes exactly them. **Phase 1 verification 2026-12-10** (`tests/test_phase1_schema_and_merge.py`, 8 read-only tests against `127.0.0.1:5433/market_intel`): 7/8 pass — 0 null keys, 0 null/non-positive `modal_price`, 0 unmigrated valid `public` rows, all 7 indexes on `market_intel.mandi_prices` `indisvalid`+`indisready`, and `EXPLAIN (ANALYZE, BUFFERS)` on Maharashtra × Tomato × Nov 2026 is an `Index Scan using idx_mandi_prices_state_commodity_date` (1 index search, 23 buffers, 0.19 ms, no seq scan). The 8th fails: the business key **(commodity, mandi, arrival_date, variety, grade) has 3,275 duplicate groups**, every one of them a same-mandi-name pair in two different districts (e.g. `Gazipur` in both `Hapur` and `Ghazipur`, `Uttar Pradesh`, identical `modal_price` 8750.00 on 2024-05-02 from the same parquet); 1,424 of the 3,275 groups hold identical prices, the other 1,851 differ. So the true natural key must include `state`/`district` (as `uq_mandi_price_record` and the 014 anti-join already do) or district spellings must be reconciled — the earlier "0 duplicate business keys" claim held only for the district-aware key. `db/migrations/015_market_intel_indexes.up.sql` added `idx_mandi_prices_state_commodity_date` (302 MB, `CONCURRENTLY`); the Karnataka × Arecanut 5-year series went 7,137 ms (268 index searches via the `uq_mandi_price_record` skip-scan) → 1,940 ms cold / 152 ms warm (1 index search). All three migrations applied and rolled back cleanly on a fresh scratch database. **2026-11-26:** `db/init/009_phase1_data_foundation.sql` applied to the permanent DB (127.0.0.1:5433/market_intel). `scripts/phase1_build.py --masters` → 30 states, 632 districts, 362 canonical commodities (386 raw spellings → 386 aliases), 6,497 mandis (637 active in the last 30 days, 5,113 geo-matched); `--dq` → 85,380 commodity×mandi quality rows with 0–100 `data_quality_score`; `--aggregates` → 4,108,636 daily per-mandi price aggregate rows; coverage report: Karnataka staples score 57.5–64.3 with 1,384 mandis un-geocoded). Spec: `docs/forecasting/PHASE_1_DATA_FOUNDATION.md` (own STATUS/EVIDENCE block). Tests `tests/test_phase1_normalize.py` (incl. live SQL parity of `fpi_norm` over the full raw vocabulary), `test_phase1_dq.py`, `test_phase1_reports.py`, `test_phase1_aggregates.py` (real builders over synthetic ZZPhase1* fixtures, cleaned up after) — `Ran 32 tests — OK`. Fixes made during the build: `is_active` now derived from a `MATERIALIZED` CTE over the 30-day window (correlated EXISTS re-scanned all 4.26M raw rows per mandi and did not finish); aggregates group to (commodity, mandi, day) with `mode()` state/district resolution so district-name variants cannot split a pair-day (PK violation); `dq.py` pair-stats select fixed (`min(state_id2)`), scoring loop `obs_days` derived from expected/missing-day pct; `reports.aggregate_coverage` skips NULL scores.
- **NOTES:** This is the data-foundation "Phase 1" from `docs/forecasting/PHASE_0_AUDIT.md` — distinct from the older Phase-1 note in §12 (archive restore + /accuracy/summary fix), which stays outstanding. Build verified `Ragi (Finger Millet)` (1,490 rows) and `Ragi(Finger Millet)` (2 rows) merge into one canonical commodity. Raw `mandi_prices` rows were never modified; every step is additive and idempotent.
- **2026-12-15 (promotion backlog, surfaced by the story-1.4 full-suite run):** `test_no_unmigrated_valid_public_rows` went red — **1,619,719** landing rows fail a raw-key comparison against the store. Read-only probes (`logs/phase1_backlog_probe_20261215.txt`): the rows landed in bulk (history backfills and daily ingests, arrival dates 2026-04-14→2026-12-14 plus 2020-era history) but were never promoted — `scripts/daily_job.py` promotes only `max(arrival_date)`; **1,619,710 of 1,619,719 resolve through the alias maps**, Tamil Nadu dominates (1,098,296), and 247,949 carry raw state spellings (`Chattisgarh`, `Uttrakhand`, `NCT of Delhi`, `Keralam`) the store never holds (the 018 trigger canonicalizes on write). The test had pinned the 014-era raw-spelling match; it now checks raw-key presence first, then resolved-space presence (the same `fpi_canonical_*` expressions the promotion path uses) on the raw-miss set only. The raw pass shows those 1.6M are spelling mismatches whose rows are already present under the store's canonical identity — the genuine backlog is **20,043 rows** on four days (2026-11-25: 3, 12-05: 85, 12-10: 4,679, 12-11: 15,276), confirmed independently by the driver's dry run and pinned by the test (5:23 runtime; full-table correlated probes need 13 min–3 h and were abandoned). New gated driver `services/forecast/scripts/promote_landed_backlog.py`: dry run by default, `--apply` replays the production `_ARCHIVE_EXISTING` + `CanonicalUpsert` statements per arrival day (no data.gov.in calls), stamps `source_file = 'landing-backfill:<day>'`, one commit per day, anti-join idempotent. **Applied 2026-12-15 22:00–22:05 IST** (user-approved fix-the-failing-tests request; job log `fpi-backlog-promotion`, exit 0, 4 per-day commits): the canonical store now holds **32,669** rows stamped `source_file = 'landing-backfill:<day>'` (2026-11-25: 56, 12-05: 5,997, 12-10: 11,340, 12-11: 15,276) plus 8,760 `landing-backfill:*` rows in `market_intel.ingest_dupe_log` from the per-day archive step. Per-day counts exceed the dry-run estimates because the plan's NOT EXISTS anti-join only counts rows missing under one resolution path while the replayed production upsert promotes everything resolvable. The script's own `promoted` tally is misleading (prints the final CTE statement's rowcount — the PLAN §13 rowcount trap, always 1/day); the DB counts above are authoritative. Follow-on: `market_intel.commodity_mandi_data_quality` was refreshed from the grown canonical store so the reconciliation report's dq difference returns to 0.

## 15. Phase 3 — baseline models and walk-forward backtests

- **STATUS:** APPROVED - implemented (code, schema, tests; production run gated on the Phase 2 rebuild + full suite)
- **LAST UPDATED:** 2026-11-26
- **STATUS EVIDENCE:** 2026-11-26 — `db/init/011_phase3_baselines.sql` applied (schema `backtests`: backtest_runs, baseline_predictions, baseline_metrics, v_baseline_leaderboard). `baselines/` (naive, seasonal_naive, ma7, ma30; rolling-origin walk-forward: 12 origins spaced 30d, exact-date actuals only, paired-fair point sets, approval = beats BOTH baselines AND n_points >= 30) + `scripts/phase3_backtest.py` (dry run / --commit). Tests `test_phase3_models/test_phase3_backtest/test_phase3_persist`: `Ran 39 tests — OK`; scoped dry run on live data (Ragi KA state) produced the 16-row leaderboard, 0 approved (n=22 < 30 — gate working). Spec: `docs/forecasting/PHASE_3_BASELINES.md`.
- **NOTES:** Models that beat both baselines are still rejected while the shared point count is under 30 — approval waits for the pooled mandi-grain run. Production `--commit` run waits for: rebuild completion, full 141+ suite green, checksum diff (1,549 keys) unchanged, leakage probe re-run (§13). Phase 4 model training not started (blocked by instruction until Phase 2 finally closes).

## 16. CI/CD repair (2026-12-05)

- **STATUS:** APPROVED - implemented (CI runs `47482073365`, `48467160798`, `48467473783` green; tag `v2026.12.10`)
- **LAST UPDATED:** 2026-12-10
- **STATUS EVIDENCE:** 2026-12-05 — reproduced the failures from run `46930381523` (push `a751d85`) and fixed the three causes. (1) **Unseeded CI database:** the 160-test suite includes real-data integration tests; CI applied the schema to an empty Postgres, so 22 tests failed / 5 errored (`mandi_geo` empty, no `model_selection`, no `futures_prices`, missing Tomato). New `services/forecast/scripts/ci_seed.py` inserts a deterministic India-shaped fixture (27 state centres + AP/Karnataka/Maharashtra mandis, fresh/stale Tomato and Ragi, Onion/Potato calendar coverage, 130 gate-passing backtests, stored forecasts) and runs the real `build_masters`/`build_aggregates` builders; `.github/workflows/ci.yml` calls it after “Apply schema”. The seed refuses to run on a non-empty `mandi_prices` without `--force` and re-runs are idempotent (verified twice: 5,300 prices / 131 geo mandis / 130 model_selection / 56 forecasts both times). (2) **Fresh-install schema bug:** `008_feature_store.sql` created the v1 `features.dim_*` layout, then `010_phase2_feature_pipeline.sql`’s `CREATE TABLE IF NOT EXISTS` silently kept it, leaving `features.mandi_neighbours` FK-bound to the empty `features.dim_mandi`; inserting `public.mandi_master` ids raised `ForeignKeyViolation`. 010 now drops the v1 tables only when `features.dim_mandi` exists (no-op on a migrated DB) before creating v2; verified on a fresh PostgreSQL 18.7 cluster that `features.mandi_neighbours` references `public.mandi_master`. (3) **Hadolint DL3066:** both Dockerfiles now create/use numeric UID/GID `10001:10001` instead of `USER fpi` / `USER next`; `hadolint v2.14.0` exits 0 on both, and both images were built locally with Podman and run as `uid=10001 gid=10001` (`/srv` writable by `fpi`). Also pinned `timescale/timescaledb:2.32.1-pg16` (the moving `latest-pg16` tag hid the schema bug) and `hadolint/hadolint:v2.14.0`, and renamed the colliding `ZZDistrict1/2` test fixtures to `ZZFeatureDistrict1/2`. Verification on a fresh local database: all `db/init/*.sql` apply with `ON_ERROR_STOP=1`, then seed, then `Ran 160 tests in 3.275s — OK`; re-applying all init files is a no-op (no v1 tables recreated, 5,300 prices preserved). The same flow was re-run against the pinned CI image (`timescale/timescaledb:2.32.1-pg16`, PostgreSQL 16.16): schema + seed + `Ran 160 tests in 14.239s — OK`, and `features.mandi_neighbours` FKs point at `public.mandi_master`. GitHub Actions run `47482073365` (push `2cd8f69`) is green: `forecast-tests` 1m09s, `dashboard-build` 38s, `compose-and-dockerfile-lint` 6s — the first passing `ci` run in the repository. **2026-12-10:** the Step 10 change set (30 files) passed CI on `55fd9e3` (run `48467160798`) and the docs follow-up `bfdc66f` (run `48467473783`), all three jobs green; the local fresh-schema run is `Ran 165 tests — OK` (5 new `data.gov.in` retry tests). Both commits are tagged `v2026.12.10`.
- **NOTES (2026-12-05):** the live `pgdata/` cluster (started on 5433 for the deployment dump) held **8,630,604** `mandi_prices` rows at dump time (2020, 2021, 2025, 2026; max `2026-11-25`; source `agmarknet-hf`); the first daily ingest brought it to **8,637,247** rows with max `2026-12-05` (§17). It still has **no** Phase 1 masters, no `features`/`backtests` schemas and no TimescaleDB extension. This conflicts with the §13–§15 evidence, which described a different database state; treat `pgdata/` as the current raw-data source. The fresh dump `backups/fpi-live-20261205.dump` (921 MB, SHA-256 `38e1ea10…`) was restored on PG18.7 in 5m55s with matching counts; the deployment guide now treats it as public-only: after restore it applies `009`–`012` and runs `phase1_build.py --all` (guide §7.4), verified on the restored copy (8,238,442 daily aggregates). Real-data suite on that copy after the collation fix: `Ran 160 tests ... FAILED (failures=4)` — 156 pass; the 4 remaining failures are data-dependent (3 crop-view need fresh arrivals, 1 futures table empty) and addressed by the first `run_daily.sh` / NCDEX ingest (guide §8.2–§8.3).
- **NOTES:** The CI seed is a fixture, not production data; the deployment guide does not use it. Cloud provisioning remains blocked on credentials/domain/spend confirmation (§10 NOTES).

## 17. Step 10 — daily job, cron, accuracy tracking (2026-12-05)

- **STATUS:** APPROVED - implemented (dev host; the compose scheduler default moved to 22:00 IST too)
- **LAST UPDATED:** 2026-12-10
- **STATUS EVIDENCE:** 2026-12-05 11:23–11:27 IST — manual `FPI_SKIP_PODMAN=1 services/forecast/scripts/run_daily.sh` against the live PG18 `pgdata/` cluster exited 0. The backfill fetched **6,643** rows (8,630,604 → **8,637,247**; latest arrival 2026-11-25 → **2026-12-05**); `daily_job` logged 50 recommendations; `data_health` reported the feed current (the 10-day historical hole and 50 spelling-only mandi pairs remain alerts). The first run forecast **0** pairs because `top_pairs` ranked raw row counts and 296 of the top 300 were new mandis with <37 days of history. Fixed with `app/forecasting/selection.py` (distinct arrival days, ≥37-day history, recent activity), shared by `daily_job.py` and `backtest.py`; it selects **160** forecastable pairs. A manual recent backtest then tested **160/160** series (95 gate-passing); the next `daily_job` produced **79** pair forecasts / 81 gated / 0 ungated-skipped and **553** forecast rows across 12 commodities and 30 mandis. `crontab -l` now has the three dev-host entries from `deploy/local/fpi-cron.sh` (daily 06:30, backup 02:00, healthcheck every 15 min); healthcheck logs a skip until `FPI_DOMAIN`/`API_DOMAIN` are set.
- **STATUS EVIDENCE (2026-12-10 — schedule fix, first real accuracy rows):** the 2026-12-06…09 cron runs never fired (laptop off) and the 2026-12-10 `@reboot catchup` at 09:03 found only **221** rows, all `arrival_date = 2026-12-10`: the resource's `updated_date` is `03:00:28Z` (08:30 IST) and `total` is 221, i.e. data.gov.in replaces its snapshot each morning and holds only the current day, so a post-08:30 catch-up cannot recover the previous day. The daily slot was moved **06:30 → 22:00 IST** in `crontab` (`0 22 * * *`), `docker-compose.yml`, `services/forecast/scripts/scheduler.py` and the docs; 22:00 captures the finished day, and a pre-08:30 boot can still catch up. While proving the cron path, a lock bug was found and fixed: `exec 9>` ran before `pg_ctl start`, so the postmaster inherited the lock fd and every later run silently skipped (`another fpi-cron run holds …` at 09:11). `ensure_pg` now starts Postgres with `9>&-`; after restarting the cluster the wrapper ran **09:11:22–09:15:04 IST, exit 0**, ending with `=== 2026-12-10T09:15:04+05:30 done ===`. The run fetched **221** rows (8,639,606 total, latest `2026-12-10`), forecast **82** pairs (**81** gated, **77** ungated-skipped), logged **42** recommendations, archived **0** forecast rows (cutoff 2026-10-11), and `data_health` kept the 130-day hole + 50 spelling-only mandi alerts. `forecast_evaluations` was still 0 because no actual exists for 2026-12-06…09; a manual `evaluate_yesterday(for_date=2026-12-10)` then inserted **10** real rows (Roorkee/Hindol, horizon 5) and `scripts/accuracy_report.py --days 30` printed: Potato n=2 MAPE 3.78%, Banana 1/5.26%, Pumpkin 1/11.91%, Onion 2/32.02%, Brinjal 1/32.50%, Bottle gourd 1/36.36%, Cauliflower 1/66.67% (single-day sample, not a quality verdict). The nightly backup at 09:06–09:08 wrote `backups/fpi-db-20261210-090627.sql.gz` (919 MB, verified; retention `kept 6 of 6`). A cold-start check then stopped PostgreSQL and ran the same wrapper: it started PG18, the postmaster had **0** open `fpi-cron.lock` fds (`/proc/<pid>/fd`), wrote `fpi-db-20261210-092457.sql.gz` (919 MB, verified; `kept 7 of 7`), and released the lock. `daily_done_today` now counts only a completed run at/after 20:00, so a 09:00 boot-time catch-up (partial feed) cannot make a later boot skip the full evening capture; the backup check is unchanged. The 2026-12-11 22:00 run is the first natural cron run.
- **ACCURACY:** `db/init/012_forecast_accuracy.sql` applied to the live DB: idempotent `forecast_evaluations` unique index plus `backtests.v_forecast_vs_actual`, `v_forecast_accuracy`, `v_forecast_accuracy_by_commodity`. `evaluate_yesterday()` now uses `load_daily_actuals()` — the same daily aggregate the forecaster was fitted on — instead of a raw variety row. Synthetic check on the scratch DB: one evaluation inserted, a repeat inserted 0, MAPE 10.0% in the view. `scripts/accuracy_report.py --days 30` prints the per-commodity table and `run_daily.sh` appends it to the daily log. `scripts/backfill_evaluations.py --days 90` (also in the daily run) scores past target dates missed by a gap or restore; it ran standalone with 0 due dates.
- **BACKUP:** `deploy/local/fpi-cron.sh backup` against the live cluster exited 0 and wrote `backups/fpi-db-20261205-120213.sql.gz` (919 MB; `gzip -t` OK); retention printed `kept 5 of 5, removed 0`. The first wrapper runs exited 1 in retention for two reasons, both fixed: `deploy/nirvana/prune-backups.sh`'s `pick_buckets` returned the last false `[ n -ge max ]` test under `set -e` (added `return 0`), and `services/forecast/scripts/backup.sh` split `$(ls ...)` paths on the space in this repo path (rewritten with `mapfile` arrays; verified with 20 synthetic dumps in a space-containing directory and through the wrapper with a fake `pg_dump`). `deploy/nirvana/healthcheck.sh` is wired into the 15-minute cron entry and logs `healthcheck skipped` until `FPI_BASE_URL`/`FPI_API_BASE_URL` (or `FPI_DOMAIN`/`API_DOMAIN`) are set.
- **NOTES:** the first accuracy rows appeared on 2026-12-10 (10 rows for target 2026-12-10; the 2026-12-06…09 targets have no actuals because the laptop was off and the feed had already reset). Cron on this laptop is the dev-host fallback; the cloud VM uses the compose `scheduler` (also 22:00 IST) plus the host backup/health cron in the cloud guide §9–§10. The NCDEX one-off ingest fetched 112 rows for 2026-12-04 so the futures strip and its test have data.

## 18. Phase 2 (data track) — name canonicalization, price hygiene, calendar gap ledger (2026-12-11)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-12
- **STATUS EVIDENCE:** 2026-12-11 — `db/migrations/017_canonical_names_hygiene.up.sql` and `db/migrations/018_gap_classification.up.sql` applied to the live `pgdata/` cluster (PG 18.7, `plpgsql` only — no TimescaleDB; jobs `mig-017` and `mig-018`, exit 0). 017: `public.state_alias` **35** (`state_master` corrected to `Chhattisgarh`/`Delhi`), `public.commodity_alias` **478** (395 exact + 83 normalized), `public.location_alias` **8,101** (7,808 exact + 293 normalized; 5 test rows since removed), rewrite pass **858,690** spellings (854,689 `state_name`, 4,001 `commodity_name`), `market_intel.name_quarantine` **0**; the trigger `trg_fpi_normalize_prices` canonicalizes state, district, market and commodity on write. 018 adds `known_upstream_gaps` (**2** curated windows: 2025-11-07…11-28 and 2026-04-22…11-25), the run-granular `v_feed_coverage` (counts only `status='ok' AND finished_at` runs, caps year backfills at their last successful update, drops future days), `v_gap_day_class` as the single class decision, `commodity_mandi_data_quality`, and district/mandi canonicalization in the trigger. Rebuild (`services/forecast/scripts/phase2_build.py`, `-c work_mem=1GB -c enable_nestloop=off`; district-scoped matching in `canonical.py` also fixed 017's swapped geo columns — link rebuild 11.8 s, previously ~8 min): link ledger **7,598** triples (**5,885** exact + **218** normalized matched; **1,495** unmatched — 936 `unmatched_geo_mandi`, 380 `unmatched_geo_state`, 179 `unmatched_geo_district`); `market_intel.price_quarantine` **198,985** rows, all `price_spike` (0 non-positive, 0 min>max, 0 outside min/max) across 21,456 series — flagged, never deleted or rewritten; `market_intel.arrival_availability` **120,908** series with **0** arrival-days (the feed carries no arrivals field; `arrivals_tonnes` is NULL, never 0); `market_intel.commodity_mandi_data_quality` **120,908** series / **28,241,707** rows (21,501 series with outliers, latest report 2026-12-10); `market_intel.calendar_gaps` **7,548,074** runs over 53,480,456 series-days — **7,524,228 upstream_gap** (53,323,747 days on 98,208 series) and **23,846 ingest_gap** (156,709 days on 12,642 series, 2026-11-26…12-09).
- **CLOSEOUT EVIDENCE (2026-12-11, re-verified 2026-12-12 on `127.0.0.1:5433/market_intel`):** zero `ZZTest*` / `ZZFeatureDistrict*` rows across `market_intel.mandi_prices`, `market_intel.price_quarantine`, `public.location_alias`, `public.commodity_alias`, `public.mandi_geo` — asserted both per column and as a broader `^ZZ` prefix superset in one 12.3 s pass; `mandi_prices` exact `count(*)` = **28,241,707** (9.2 s) and `commodity_mandi_data_quality` sums to **120,908** series / **28,241,707** rows, so the store and mart are in sync and the full-series rebuild was not re-run; `calendar_gaps` = **7,548,074** rows (**7,524,228** `upstream_gap` / 53,323,747 days, **23,846** `ingest_gap` / 156,709 days) over 106,109 series with **0** series absent from the mart; the 9 duplicate business-key pairs re-confirmed live (each 2 rows, `daily_2026-11-25` vs `migrated_public_data.gov.in`); store/geo states = 31 vs 26, the 5 without geodata being exactly the state-test set; `price_quarantine` still 198,985 rows. `services/forecast/tests/test_phase2_canonicalization.py` **22 passed in 119.97 s** (exit 0) under `statement_timeout=180000`, slowest statement the 28M-row mart coverage GROUP BY at 12.99 s. The second file named in earlier task lists, `services/forecast/tests/test_phase2_names_and_gaps.py`, still does not exist (its role is inside the canonicalization file — see NOTES), so only one file was run. Full-table duplicate census over all 28M rows was not re-run: the unique key includes `source_file`, so duplicates can only differ there, and the superset debris scan plus exact counts found nothing else.
- **NOTES:** `v_gap_day_class` is the only class decision: a missing day is `upstream_gap` when `known_upstream_gaps` covers it or `v_feed_coverage` shows a successful run/backfill year, and `ingest_gap` otherwise (currently only 2026-11-26…12-09, after the last successful 22:00 run). The **179** `unmatched_geo_district` triples are preserved, not deleted: 73 have the mandi name in another district of the same state, 106 sit in districts absent from `mandi_geo` (new or renamed districts — Anupgarh, Jaipur Rural, Chengalpet, Jodhpur Rural, Deeg, Thiruvellore, Sanchore, Narmadapuram), 0 are recoverable inside the same district. **9** duplicate business-key pairs (Bhindi, 2026-11-25) differ only in `source_file` (`daily_2026-11-25` vs `migrated_public_data.gov.in`) with identical prices — kept because the unique key includes `source_file`. `ZZTestCrop` debris removed (50 price rows, 1 `state_alias`, 5 `location_alias`) and the `test_features.py` teardown now deletes its `location_alias` rows. Invariants are pinned by `services/forecast/tests/test_phase2_canonicalization.py` alone (classifier plus read-only DB tests; no production data is mutated) — the `test_phase2_names_and_gaps.py` named in earlier revisions was never created, this file absorbed both roles; the state test allows exactly the 5 states without `mandi_geo` coverage (Andaman and Nicobar, Arunachal Pradesh, Chhattisgarh, Delhi, Jammu and Kashmir) and requires ≥26 covered states (26 measured).
- **OPEN ITEMS (2026-12-11):** none block Phase 2 closeout. Carried forward by design: **179** `unmatched_geo_district` triples stay unmatched until `mandi_geo` gains the 106 absent districts; **5** states have no geodata; **9** duplicate business-key pairs stay because the unique key includes `source_file`; `v_feed_coverage` aggregates backfills by year (live runs stay run-granular), so a backfill year reads as covered from its first successful update.

## 19. Phase K — identity-stable prices (migrations 019–022)

- **STATUS:** APPROVED - implemented (019–022 applied to the live dev DB `127.0.0.1:5433/market_intel` on 2026-12-14; K3 was run in place after the roundtrip rehearsal)
- **LAST UPDATED:** 2026-12-14
- **STATUS EVIDENCE:** 2026-12-14 — K3 applied 019–022 outside a transaction on the live dev DB: `market_intel.v_mandi_prices_clean` now has 20 columns, `mandi_prices` 28,331,822 rows (baseline 28,338,459 + 6,637 archived duplicates), `market_alias` 7,801 → `market_master` 6,618 identities, 921 merges; `services/forecast/lab/k2/assertions.sql` then printed on the live DB: dup_keys 0 PASS, rows_table = rows_view = 28,331,822 PASS, unmapped 0 PASS, cross-state merges 0 PASS, 398 commodity ids categorised with 0 collisions. Check 5 (per-spelling month coverage) prints FAIL per identity by design — the source splits a market across two spellings at a month boundary (`Azadpur` Sep–Nov, `Azadpur APMC` Dec–Feb); no month is lost between source and store, and the split spellings sit in `v_market_merge_review`. `services/forecast/tests/test_phase_k2_identity.py` now runs (12 tests, no skips) — 3 of its assertions were repaired, see NOTES.
- **NOTES:**
  - **R2 dedupe.** 6,637 duplicate 7-column business keys on 28,338,459 rows: 6,633 price-identical (6,633 extra rows — parquet vs data.gov.in on 2026-04-14/15/16 and 9 `migrated_public_data`), 4 with differing prices (Kanpur Arecanut / Soanf / Wheat, Tanda Wood — 4 extra rows). Extras are archived with `dedupe_reason` in `market_intel.mandi_prices_dupe_archive`; `ux_mandi_prices_business_key` then exists on the remaining 28,331,822 rows; `v_dupe_review` lists the four conflicts beside the surviving row.
  - **R3 market identity.** 7,801 (state, spelling) pairs → 3,492 candidate pairs → **921 accepted merges, 1,183 names folded, 6,618 identities**, 7,801 alias rows. The 90-day gap clause (R3.3) is new here — the K1 audit did not apply it — so this fold count is not comparable with K1's pair counts. Everything not folded is in `v_market_merge_review` with its evidence; approving one is an `INSERT` into `market_alias` with `match_rule = 'manual'`, which 020 never overwrites.
  - **R4** `v_place_rename_candidates` lists APMC-suffixed names with no plain sibling first seen since 2025-11.
  - **R5/R6** `grade_group_map` pairs FAQ with Local (the Nov 2025 label swap) and groups the other 16 grades as non_faq / size / letter / range_ref; `variety_std` is NULL for `Other`/`others`/blank, so a fake variety never enters a join.
  - **R7 commodities.** 399 spellings, 395 with a master row in `public.commodity_master`; 021 adds the three missing master rows (Avocado, Khandsari (Desi Khand), Strawberry) with ids from the identity column, recorded in `market_intel.commodity_master_added` so the down script deletes exactly those, and four alias rows (Rayee folds into the existing Mustard, id 219). `market_intel.commodity_category` takes its category per commodity from `db/migrations/021_commodity_category.csv` (Agmarknet's own 16 shop groups, 399 rows).
  - **R1 view.** `market_intel.v_mandi_prices_clean` keeps its 14 columns in order and appends `market_id, commodity_id, variety_std, grade_std, grade_group, is_price_clean`. It no longer drops bad-price rows (the old WHERE is now the `is_price_clean` column); `v_mandi_prices_price_clean` returns exactly the old row set. `v_price_identity_quarantine` lists any row that could not be given an id.
  - **Rollback path verified (2026-12-14):** `services/forecast/lab/k2/roundtrip.sh` (job `k2-roundtrip`, exit 0) applied 019–022 and then ran the four `.down.sql` scripts 022 → 021 → 020 → 019 in the same transaction, ending in `ROLLBACK`: 28,331,822 rows and a 20-column view after the ups; after the downs 28,338,459 rows (the exact baseline), the 14-column view, and no K2 object left (`to_regclass` null for all seven, 0 added master rows, 0 manual aliases). The trip caught one real bug — 021's down deleted `commodity_master` rows while its ledger's FK still pointed at them; ids now go through a temp table first.
  - **Row-set parity for the view (2026-12-14, re-measured on the applied DB):** the pre-022 view filtered rows; the 20-column view does not — it keeps all 28,331,822 rows and flags `is_price_clean` (198,985 false, all `price_quarantine` rows with `reason='price_spike'`, detected 2026-12-10 23:48). `market_intel.v_mandi_prices_price_clean` is that old row set exactly: 28,132,837 rows = 28,331,822 − 198,985. No reader breaks: no application code selects either view (the only mentions are `services/forecast/app/phase2/hygiene.py:5` as a docstring and the K2 lab scripts/assertions); app queries read `market_intel.mandi_prices` directly and apply their own filters.
  - **Applied live (2026-12-14, K3):** 019–022 ran outside a transaction on the dev DB; all seven K2 objects are present (`to_regclass` non-null), `ux_mandi_prices_business_key` holds on 28,331,822 rows, and `market_intel.mandi_prices_dupe_archive` carries the 6,637 extras (6,633 `identical`, 4 `price_differs`). The 12 K2 tests now execute their assertions; 3 failed against the live DB and all 3 were test bugs, repaired with the invariant kept: `test_category_csv_matches_the_table` joined the curated CSV straight to `commodity_master.canonical_name` instead of the shipped `commodity_alias → commodity_id → commodity_category` path (through that path all 399 CSV rows resolve: 387 by `agmarknet_name`, 12 by `commodity_name`); `test_view_definition_has_no_filter_of_its_own` flagged the `WHERE` inside the view's `is_price_clean` EXISTS sub-query and now asserts the real invariant (no top-level filter clause, view row count = base row count); `test_j2_markets_keep_their_months` demanded Nov 2025 from an identity whose parquet source has no November rows at all (Jalandhar City (Jalandhar) stops in October, its APMC spelling starts in December) and now derives expected months from the archive parquet, so it asserts "no month vanishes between source and store".
  - **Suite state (2026-12-14, migrations applied):** full `pytest -q` → **232 passed, 3 failed, 0 skipped** in 573 s (baseline before the apply: 219 passed / 4 failed / 12 skipped). After the two ledger tests were corrected (below), `pytest tests/test_phase2_canonicalization.py` → **22 passed in 39 s**; the one remaining known failure is `test_no_unmigrated_valid_public_rows` (310,754 legacy rows, migration 014 scope — pre-existing, unrelated to K2). **Dry-run evidence:** `gaps.refresh()` inside `conn.transaction(force_rollback=True)` on the app's autocommit connection staged 7,574,779 rows / 56,353,850 gap-days in 322.0 s and rolled back (`logs/gaps_dryrun.log`) — the temp-table + named-cursor path works at scale. Every staged row classifies `upstream_gap` because `v_gap_day_class` covers all 2,672 days of the observed span with collector-run evidence (`v_feed_coverage`); `ingest_gap` appears only for a day no run ever requested, which is what `classify()` now proves on a synthetic day map in the two repaired tests.

## 20. Phase B — entity, seasonal and exogenous foundation (migration 024)

- **STATUS:** APPROVED - implemented (024 applied to the live dev DB 2026-12-14, ledger row written; weather series not yet loaded — see OPEN)
- **LAST UPDATED:** 2026-12-14
- **STATUS EVIDENCE:** 2026-12-14 — `db/migrations/024_entity_exogenous.up.sql` applied in one transaction (`logs/fpi_024_apply.log`: 8/8 steps, `DONE all steps in 425.8s`, exit 0) and recorded in `market_intel.schema_migrations`. Live counts after apply: `commodity_entity` 368, `geo_entity` 6,618 (one row per `market_id`; 5,172 `coordinated`, 1,446 `missing_coordinates`), `crop_cycle_window` 8, `msp_series` 24, `features.calendar_daily` 2,922, `features.futures_daily` 112, `features.weather_daily` 0, `features.v_weather_seasonal` present.
- **NOTES:**
  - Three statements in the migration were wrong before the apply and were fixed: the `geo_entity` upsert multiplied rows on `public.mandi_geo`'s 232 normalized-name duplicates (now a `LATERAL … LIMIT 1` pick per market); `crop_cycle_window` selected columns `market_intel.crop_seasons` does not have and inserted NULL into a PRIMARY KEY column (now two inserts — state-resolved windows from `features.crop_calendar` via `public.state_master`, national ones from `crop_seasons` with an `(all)` state sentinel); the monsoon `FILTER` clause sat after `OVER (...)` (PostgreSQL requires it before), so step 5 aborted and the whole transaction rolled back cleanly.
  - `arrivals_tonnes` is NULL on all 28,331,822 rows and no ingester writes it — the hygiene rule ("missing stays NULL, never 0") holds, but arrivals cannot be a feature until a feed populates it; downstream models must key on `arrival_is_present`, not on a zero.
  - **OPEN:** `features.weather_daily` needs the real NASA POWER load (`services/forecast/lab/ingest_weather.py`, endpoint reachable, HTTP 200) — a bulk write held back by the 2026-12-13 write policy (bulk loads need an explicit new approval).

## 21. Multi-horizon redesign (2026-12-14 request) — status tracker

- **STATUS:** APPROVED - implemented for Phases A (partial) and B; later phases pending (see below)
- **LAST UPDATED:** 2026-12-14
- **STATUS EVIDENCE:** 2026-12-14 — §19 (019–022 applied live, K2 tests 12/12 pass) and §20 (024 applied, `logs/fpi_024_apply.log`, exit 0); suite 232 passed / 3 failed / 0 skipped (`logs/pytest_full.log`); NASA POWER endpoint verified reachable (HTTP 200, 2026-12-14).
- **What landed:**
  - Phase A (data repair / ingestion continuity): weather ingester `services/forecast/lab/ingest_weather.py` (real NASA POWER, no keys) and audit tooling `services/forecast/lab/coverage_audit.py`; the autocommit bug that emptied `market_intel.calendar_gaps` found and fixed (`services/forecast/app/phase2/gaps.py`, one explicit transaction); ledger rebuild itself pending the bulk-write approval (§19 suite state).
  - Phase B (entity/seasonal/exogenous): migration 024 applied — §20.
  - Evaluation integrity: migration 023 applied (origin/horizon/model columns, accuracy views); `services/forecast/scripts/backfill_evaluation_columns.py` and `scripts/diagnose_live_accuracy.py` landed with it.
  - Forecast engine: multi-horizon model plumbing extended (`services/forecast/app/forecasting/engine.py`, `series.py`, `selection.py`, `app/crop_view.py` — app reads moved onto the canonical-store columns).
- **Pending (blocked on the bulk-write approval):** the NASA POWER weather load into `features.weather_daily`, and the 7.5M-row `calendar_gaps` rebuild (`scripts/phase2_build.py --gaps`). Both are dry-run proven on 2026-12-14: the weather ingester's `--dry-run` fetched real POWER series for 27 states (347 days each from 2026-01-01, ~9,369 rows, 28 s, `weather_daily` still 0 rows afterwards — `logs/weather_dryrun.log`); the gap rebuild staged 7,574,779 rows and rolled back (see §19).


---

## 22. Phase A executed — live error audit, evaluation integrity, gap repair

- **STATUS:** APPROVED - implemented (P0 and P1; the gap backfill is running as a
  supervised job and re-runs the two marts when it finishes)
- **LAST UPDATED:** 2026-12-14
- **STATUS EVIDENCE:** 2026-12-14 18:2x-19:1x IST on `127.0.0.1:5433/market_intel`
  (PostgreSQL 18.7): `db/migrations/025_evaluation_integrity_repair.up.sql`
  applied in one transaction; `lab/eval_forensics.py --verify` → 5/5 PASS;
  `GET /api/v1/accuracy/summary` → 200 with live mean 18.70 %, median 14.29 %,
  bias +6.89 % (actual − predicted), direction 50.0 %, holdout benchmark 4.57 %
  over the same 92 series; `lab/coverage_audit.py --apply` → 0 verified upstream
  gaps, 8 recoverable holes; 2-day backfill smoke promoted 39,162 rows in 146 s.
- **P0 root causes found (each measured, not inferred):**
  1. **Statistic mismatch.** The API published a live *mean* beside the
     backtest *median* (4.73/6.50/9.62 %). Same-population means are 7.70/10.82/19.37 %.
  2. **Benchmark population.** The quoted backtest comes from
     `horizon_selection` (2,851 pairs, min of four models on the selection
     folds) and contains **none of the 92 live series**; their honest
     `model_selection.holdout_mape` is 4.57 %.
  3. **Look-ahead rows.** 628 `price_forecasts` rows are generated *after* their
     `forecast_for_date` (daily re-runs rewrite the rolling window); the
     evaluator scored every row for the date and ignored `generated_at`.
  4. **Lead ≠ horizon.** `horizon_days` is the run's window offset; the lead the
     market had to move is `forecast_for_date - data_cutoff_date`.
  5. **Bias sign.** `signed_pct_error` is predicted − actual; no absolute bias
     column existed. Direction on live data is 50.0 % — no skill.
  6. **Regime shift is real but narrow.** Median origin→target move in the live
     window is 0.0 %, p90 is 16.7 %, and 7 of 92 series moved more than 50 %
     (e.g. Cauliflower Roorkee 600 → 1,800 ₹/quintal in five days) while
     `seasonal_naive` kept the 7-day lag. The 18.7 % mean is therefore the tail
     of a few violent series, not a uniform drift.
- **What changed:** migration 025 (lead_days, bias_error, bias_pct,
  forecast_generated_at, quality_flag, unique evaluation key, honest
  `v_live_accuracy_by_horizon`, `v_accuracy_claim_check`,
  `market_intel.v_series_continuity_sli`); `engine.evaluate_yesterday` now
  scores one issuing run per key, computes lead from the data cutoff, upserts;
  the accuracy endpoint returns scored-only rows, both statistics, the corrected
  bias sign, the holdout benchmark beside the selection one, and freshness with
  `freshness_ok`; `lab/eval_forensics.py` audits, repairs and verifies.
- **P1 findings:** 019–022 are applied (16:22–16:25 today, `schema_migrations`);
  `known_upstream_gaps` was **empty** although 018 loads a curated row (restored
  the 2025-11-07 row); `calendar_gaps` was **empty** (autocommit bug already
  fixed in `app/phase2/gaps.py`, rebuild was blocked on approval — now running);
  `commodity_mandi_data_quality` was **14,597 rows behind** the store; price
  bounds are clean (0 inverted, 7 modal-outside, 0 non-positive, 0 NULL modal);
  `arrivals_tonnes` NULL on all 28,346,419 rows by design.
- **Gap repair is possible, not an upstream loss:** the probe found 0 verified
  upstream gaps and 8 recoverable holes (2026-04-21, 2026-06-02/03, 2026-07-07,
  2026-08-04/05, 2026-09-01/02 sampled), so the missing months were never
  requested rather than absent from the source. Job `gap-repair-2026` backfills
  2026-04-21..2026-11-25, then rebuilds `calendar_gaps` and the quality mart;
  resume command is the same command (the loader skips days at ≥98 % coverage).
- **Rollback:** `psql -f db/migrations/025_evaluation_integrity_repair.down.sql`
  restores the pre-025 view and drops the added columns; backfilled price rows
  are tagged `source_file LIKE 'data.gov.in:history:%'` and are removable per
  day; `--repair` recomputes the evaluation columns at any time and never
  touches prices.
- **OPEN:** the backfill and the mart rebuild finish out of band; `features.weather_daily`
  still needs its own load approval; direction accuracy 50 % is a model problem,
  not an evaluation one — it is now visible instead of hidden.

## 23. Phase A pillars 3–4 — ingestion continuity verified, serving SLO, alert hygiene (2026-12-14)

- **STATUS:** APPROVED - implemented (alert damping + serving-SLO breach alert;
  pillar 3 read-path and pillar 4 recommendations recorded below)
- **LAST UPDATED:** 2026-12-14
- **STATUS EVIDENCE:** 2026-12-14 — `pytest tests/test_phase_b.py -q` →
  `7 passed in 3.23s` (6 baseline + new `TestAlertDedupe`); stubbed
  `daily_job.run` with `pairs_forecast=0` emitted the breach alert
  "serving SLO breach: 0 forecasts issued for 2026-12-14 (skipped 121,
  gated 179)"; `grep` confirms every API read path queries
  `market_intel.mandi_prices` (no `public.mandi_prices` reads outside
  ingestion/promotion).

**Pillar 3 — production ingestion and serving readiness**

- **Read paths.** All API modules (`app/main.py`, `app/market.py`,
  `app/crop_view.py`, `app/recommend.py`) read `market_intel.mandi_prices`;
  `public.mandi_prices` is landing-only (written by `ingestion/datagov.py`,
  promoted by the loader). Nothing serves from the landing table.
- **Live loop state.** The 18:07 IST run issued **0 forecasts** (121 pairs
  skipped — fewer than `MIN_OBS_90D = 20` rows in the 90-day window because of
  the April–November hole; 179 gated at `model_selection.mape > GATE_MAPE
  = 0.12`). The run exited 0, so nothing was wrong by its own lights. The same
  run's backtest reported 231/300 gate-passing, i.e. the gate outcome and the
  serving outcome disagree only because of the history check — the fix is the
  running gap backfill, not new model code.
- **Fixed: silent zero-serving.** `daily_job.run` now raises a `daily_job`
  error alert ("serving SLO breach: 0 forecasts issued…") whenever
  `pairs_forecast == 0`, so an outage is visible at `GET /admin/health` the
  same day.
- **Fixed: duplicate alerts.** `health.alert` had written 4 identical
  `data_health` warnings on 2026-12-14 (one per healthcheck pass). It now
  suppresses an identical `(job, severity, message)` inside
  `FPI_ALERT_DEDUPE_HOURS` (default 12; `0` disables) and returns whether a row
  was written.
- **Earlier failure closed.** The 2026-12-13 `UndefinedColumn: column
  "commodity"` crash came from `series.load_daily_actuals` selecting legacy
  column names from `market_intel.mandi_prices`; the current code aliases
  `commodity_name AS commodity, market_name AS mandi` and the evaluations for
  2026-12-13 (142 rows, `pct_error`/`direction_correct`/`bias_error` filled,
  0 flagged `lookahead`) prove the loop scores correctly now.
- **SLA/reference doc.** `docs/forecast/live_monitoring.md` rewritten: SLO
  table (freshness, continuity, serving availability, evaluation coverage and
  integrity, alert hygiene) with measurement SQL, alert routing and damping,
  per-breach runbook, and the incident record.

**Pillar 4 — model and product readiness recommendations** (no code changed)

1. **Sequence after the backfill.** Rebuild the marts, rerun the backtest, and
   only then re-open the horizon ladder: today's `model_selection` was fit on a
   store with five empty months, so its 0.13 mean MAPE will move.
2. **Serve the gate, not the silence.** Pairs that fail the gate are withheld
   by design; the dashboard should show "withheld (accuracy below gate)" rather
   than an empty section, so a farmer sees honesty rather than absence.
3. **Direction accuracy (50 %) is the next model problem** — it is measured
   correctly now and it is where a seasonal/exogenous feature block (phase B
   entity + weather) should aim first; error magnitude is already acceptable.
4. **Entity model before more horizons.** `v_series_continuity_sli` shows the
   per-series coverage that decides whether 30/60/90-day promises are honest;
   extend horizons only for series that meet the continuity SLO.
5. **Alert paging.** `job_alerts` is visible but not pushed; wire one channel
   (email or webhook) before relying on unattended operation.

- **Rollback:** `git revert` of `app/health.py` + `scripts/daily_job.py`
  restores the previous behaviour; no schema or data change in this section.
- **OPEN:** the gap backfill (job `gap-repair-2026`) and the mart rebuild are
  still running; 1:1 store↔mart reconciliation and a fresh backtest happen
  after they finish. Weather load still needs its own approval.

## Story 1.1 — honest evaluation fields (epic-data-truth), 2026-12-14

- **Implemented.** `db/migrations/026_evaluation_bucket_from_lead.{up,down}.sql`
  put `horizon_bucket` on the true lead (`lead_days`, labels `0/1-3/4-7/8-14/15-30/31+`,
  NULL when unknown) via `ALTER COLUMN ... SET EXPRESSION` (PostgreSQL 17+; dev and
  cloud are 18.7) and add `market_intel.evaluation_quality_log` for OKR-2.
- **Forensics.** `lab/eval_forensics.py` now audits the four-field population,
  residual NULLs, unscored past-due forecasts and bucket drift; `--repair` is a dry
  run (BEGIN…ROLLBACK) unless `--apply` is passed; `name_cause()` names the measured
  divergence cause and prints the query that reproduces it. Live read on 2026-12-14:
  559 scored rows, all four fields on 558 (99.82 %), 1 direction NULL backfillable,
  0 bucket drift, cause `statistic` (live mean 18.70 % vs backtest median 14.29 %).
- **Daily job.** `daily_job.run` records the share after scoring
  (`app/health.py::record_field_population`); a missing 026 warns via `job_alerts`
  instead of failing the run.
- **Verification.** `pytest tests/test_accuracy_gates.py tests/test_phase_b.py -q`
  → 19 passed; `python -m lab.eval_forensics --verify` → 7/7 assertions pass
  (bucket `derived from lead_days`, 0 rows disagreeing).
- **Applied.** `db/migrations/026_evaluation_bucket_from_lead.up.sql` ran on the dev
  DB 2026-12-14 (DO / ALTER TABLE / CREATE TABLE / COMMENT), so the bucket test runs
  for real instead of skipping.
- **OPEN (needs approval per the standing write policy):** run
  `python -m lab.eval_forensics --repair --apply` to re-derive the 1 residual
  direction NULL; no other data write was made for this story.
- **Rollback:** `db/migrations/026_evaluation_bucket_from_lead.down.sql` restores the
  023 bucket expression and drops the log table; code changes are additive.

## Story 1.2 — one row per business key, identity-aware ingest, provenance (epic-data-truth), 2026-12-14

- **Implemented.** `db/migrations/027_identity_write_path.{up,down}.sql`:
  `market_intel.ingest_dupe_log` (every landing row refused at write time because
  its business key was already held: key, prices, source file, `kept_id`, reason
  `identical`/`price_differs`) and `market_intel.v_mandi_prices_provenance`
  (kept id → all contributing source files: the row's own, 019's collapse archive,
  this log; plus `archived_duplicates`/`logged_duplicates`). Both applied to the
  dev DB 2026-12-14 after a `BEGIN`/`ROLLBACK` dry run.
- **Write path.** `app/ingestion/datagov.py` resolves each day through both
  identity maps (`public.location_alias`, which the store's own
  `fpi_normalize_prices` trigger applies, and `market_intel.market_alias`),
  inserts only what the store is missing, logs existing-key rows to the ledger
  (a replay of the same source file is not logged), logs within-batch duplicates
  against the id the insert returned, and reports per day: spellings neither map
  knows (refused, never stored raw) and spellings the two maps name differently.
  Measured over the 30 days to 2026-12-14: 2,343 spellings in both maps, 82 only
  in `location_alias`, 284 only in `market_alias`, 375 in neither (2,899 of
  113,964 landing rows, 2.5%); those are refused and reported.
- **Tests.** `IdentityWritePathTests` (5 DB tests, rolled back, no skips) and 2
  provenance tests in `test_phase_k2_identity.py`.
- **Verification (2026-12-14).** Baseline before any edit: 5 failed, 32 passed —
  all pre-existing (commodity/state alias gaps, `test_quality_mart...` count drift
  from the running `gap-repair-2026` backfill). After: 45 passed, 1 failed — the
  same mart-drift test, nothing else; `EXPLAIN ANALYZE` on both write statements
  for 2026-12-14 (14,687 landing rows) completes in ~1 s; the daily report queries
  take 0.07 s / 0.31 s; statement_timeout enforced in tests.
- **Second caller.** `lab/backfill_history.py` executes `CanonicalUpsert`
  directly, so the rewrite reaches it: it now refuses unresolved spellings and
  logs within-batch duplicates too. It read `cur.rowcount` as "promoted", which a
  statement ending in a counts SELECT reports as 1 — fixed to `cur.fetchone()[0]`.
  It now runs `_ARCHIVE_EXISTING` before `CanonicalUpsert` with its own
  `data.gov.in:history:<day>` source file, so existing-key collisions are logged
  in `ingest_dupe_log` and identical copies leave the landing table instead of
  being dropped unlogged; the per-day JSONL record gains `archived`. Measured on
  2026-12-13 in a rolled-back replay: 6,021 keys logged `identical`, 0 promoted.
- **Refusal cohort — root cause was state, not the mandi spellings (2026-12-14).**
  `_RESOLVED_LANDING` joined `market_alias` and `fpi_canonical_location` on the
  **raw** landing state, while the store's trigger canonicalises state first and
  resolves district and market with the canonical state. The feed's variant state
  spellings (`Keralam`, `Chattisgarh`, `NCT of Delhi`) therefore matched neither
  map and every row of theirs was refused — 261 spellings / 1,570 rows a week,
  nearly all of it three state spellings `public.state_alias` had known since
  2026-12-10. The write path now resolves state → district → market exactly as
  the trigger does; `UnresolvedSpellings` and `ConflictingSpellings` were moved
  to the same order so the census counts what the write path will really refuse.
  After the fix the weekly census fell to 67 spellings / 301 rows.
- **`db/migrations/029_market_spelling_curation.{up,down}.sql` — the remaining
  67, curated by one rule** (base = the spelling's `fpi_norm()` with the feed's
  decoration tokens APMC/Market/VFPCK/RM/Sub Yard/F&V removed as whole words;
  a same-state `market_master` row whose name normalises to that base → alias to
  it, largest `n_rows` on a tie; no such row → the spelling is its own market,
  identity rows in all three maps). 37 aliases + 30 identity markets, each with a
  K2 `market_alias` row and a `location_alias` row so the two maps stay in step.
  Applied 2026-12-14 after a `BEGIN`/`ROLLBACK` dry run; re-running inserts 0.
  Census after: **0 unresolved spellings / 0 rows** over 2026-12-07..13. 62
  spellings the two maps still name differently (spacing-level, e.g.
  `Villupuram(Uzhavar Sandhai )` vs `Villupuram (Uzhavar Sandhai )`) stay tracked
  by `conflicting_spellings` — writes are consistent because both the trigger and
  the write path file the store's answer.
- **OPEN (needs approval per the standing write policy):** the refused rows
  already in `public.mandi_prices` for 2026-12-07..13 (301 rows, now resolvable)
  are promoted only by a replay; today's 22:00 run will file the current day
  under the new maps. The 30-day census line above (375 in neither map) predates
  the state fix and over-counts the unknown cohort for that reason.
- **Rollback:** `db/migrations/027_identity_write_path.down.sql` drops the view
  and the ledger table; `datagov.py` changes are behaviour-changing (they refuse
  unresolved spellings), so reverting the module restores the old write path.

## Data-quality repairs for the red suite (028), 2026-12-14

Four of the five long-standing failures in `test_phase2_canonicalization.py` and
`test_phase_k2_identity.py` were data defects, not code defects. Repaired by
`db/migrations/028_data_quality_alias_and_gap_repair.{up,down}.sql` (applied
2026-12-14) plus one deliberate test-allowance widening:

- **Unaliased commodity spellings** — Chandrashoor, Coleus, macoy, pippali and
  (appearing later, from the running backfill) Jamamkhan had no
  `public.commodity_alias` row. Each now has its own uncurated
  `commodity_master` identity (ids 842–846) and an `exact` alias, the established
  pattern for an uncurated spelling (cf. 'vadang', 'Pepper garbled'). Migration is
  idempotent: re-run it as the backfill surfaces more spellings.
- **Disproved upstream gap** — gap_id 10 claimed 2025-11-07..2025-11-28 was
  upstream loss. Probed the history resource
  (`35985678-0d79-46b4-9ed6-6f13308a1d24`, Arrival_Date 17/11/2025, `limit=1`):
  HTTP 200, `total` 17,112. The curated row is deleted; those days are recoverable
  backlog, not lost data. `v_gap_day_class` still labels them upstream_gap through
  `v_feed_coverage`'s `backfill_hf:2025` attempt record — that view marks a whole
  year covered, not the days that returned rows, which is still an over-claim.
- **Mizoram geodata** — 66 store rows for one mandi, 0 `mandi_geo` rows. Added to
  `STATES_WITHOUT_GEO` in the test with the counts, per that test's own
  instruction to widen the allowance deliberately; `scripts/geocode.py` is what
  would fill it.
- **Quality mart drift — a real gap, now fixed in the pipeline:**
  `test_quality_mart_covers_every_series` was red because the mart was 12,806
  series behind the store. Cause: nothing in the daily path rebuilt it —
  `scripts/run_daily.sh` (and therefore both the compose `scheduler` and
  `deploy/local/fpi-cron.sh`) never called `phase2_build.py --quality`, so the
  mart only moved when someone ran the build by hand or the backfill reached its
  final step. `run_daily.sh` now runs `scripts/phase2_build.py --quality` after
  `daily_job.py` (soft-failing, like `data_health.py`, so alerting still runs).
  Rebuilt once on 2026-12-14: **141,108** series, matching the store at the time.
  Note that `gap-repair-2026` keeps adding series while it runs, so the mart
  drifts again between rebuilds — a live-DB invariant test is only green right
  after a refresh; the job's own final `--quality` step closes it for good.
- **Missing grade group** — the backfill stored one row (2026-09-17) of
  `TD 2 (FAQ)` (norm `td 2(faq)`) with no `grade_group_map` row, so
  `test_every_grade_in_prices_has_a_group` turned red mid-run. It is the missing
  member of the family the map already holds (`td 1(faq)`/`td 3(faq)` →
  `faq_local`); `db/migrations/030_grade_group_td2_faq.{up,down}.sql` adds it
  (applied 2026-12-14, idempotent: re-run inserts 0). Test after: 1 passed.
  Both of these are the same shape: a data defect the backfill surfaces, fixed by
  a mapping row, never by weakening the test.

## Story 1.3 — classed gaps and the continuity indicator (epic-data-truth), 2026-12-15

- **STATUS:** APPROVED - implemented (indicator live; gap ledger rebuilt 2026-12-16 after the user's written approval)
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 — gap ledger rebuilt from `market_intel.mandi_prices` (see APPLIED note below): `calendar_gaps` **8,384,558** runs / **57,814,803** gap-days (8,328,891 `upstream_gap` + 55,667 `ingest_gap`), live continuity read series 200, passing 1, window 26, required 24, `unclassed_gap_days` **308**. 2026-12-15 on `127.0.0.1:5433/market_intel` — `db/migrations/031_continuity_indicator.up.sql` applied (SLI view rebuilt on the resolved 4-part identity + `continuity_sli_top200`; 200 rows, 1 passing, window 26, required 24); `app/health.py::continuity_indicator` returns the frame with `unclassed_gap_days` (was 0 while the ledger was empty); `pytest tests/test_phase2_canonicalization.py::GapClassifierTests` plus the new indicator and ledger DB tests → 9 passed; `scripts/daily_job.py` refreshes the matview (`REFRESH MATERIALIZED VIEW CONCURRENTLY`) and reports the indicator, failures landing in `job_alerts`; `GET /admin/health` carries the same `continuity` block.
- **NOTES:**
  - Five-day acceptance: 018 stores one ledger row per same-class stretch, so "five gap records, one per day" is proven at the day level — `classify()` expanded to days by `test_five_day_hole_records_every_day_once`, each day carrying a class, none twice. A per-day table would 7× the ledger (56M rows) for no consumer.
  - The 025 view grouped by (commodity, mandi) from before 029: after identity resolution one series could hold two ranks. 031 rebuilds it on `(state, district, market, commodity)` and adds `months_spanned` so a young series is told apart from a holey one; `lab/coverage_audit.py::continuity_sli` reads the matview, one definition for the audit and the health read.
  - **APPLIED (2026-12-16):** after the user's written approval ("apply gap ledger"), `scripts/phase2_build.py --gaps` rebuilt the ledger from the canonical store (job `gap-ledger-apply`, exit 0; log `.fpi-scratch/gap_ledger_apply.log`: `gaps: 8384558 gap runs over 57814803 series-days (8328891 upstream, 55667 ingest)`). `calendar_gaps` now holds **8,384,558** runs / **57,814,803** gap-days across 2020-01-02…2026-12-15 — **8,328,891 `upstream_gap`** (57,508,228 days) and **55,667 `ingest_gap`** (306,575 days). Pre-approval dry run 2026-12-15: 8,399,520 records / 57,720,832 gap-days, rolled back. Live continuity read after the rebuild: series 200, passing 1, window 26, required 24, `unclassed_gap_days` **308** (top-200 `no_request_evidence` residue), no longer a hidden 0.
  - **Pre-existing red tests (left alone):** `IdentityWritePathTests` (7) fail because `normalize()` drops `ZZTestState` under the default `INGEST_STATES`, and `test_every_commodity_spelling_is_aliased` exceeds the 180 s statement timeout — baseline 24 passed / 8 failed before this story's changes. **Fixed later the same day (03e2913):** the 7 were a test-fixture bug (`feed_row` fed a state the production allowlist correctly refuses); they now pass. **2026-12-15 (story 1.4 closeout):** the spelling-timeout failure did not reproduce — the 36 non-reconciliation tests in the file pass (259.9 s).

## Story 1.4 — stores reconcile to the canonical count and farmer reads never touch legacy (epic-data-truth), 2026-12-15

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-15
- **STATUS EVIDENCE:** 2026-12-15 on `127.0.0.1:5433/market_intel` — `db/migrations/032_reconciliation_log.up.sql` applied (log table, DDL only, no bulk write); `app/phase2/reconcile.py::report()` measured live: dq-mart and gap-ledger differences 0, `all_reconciled` true for those stores (the aggregate store is still fed from legacy until story 1.5's rebuild, so its difference is reported, not zero); `scripts/daily_job.py` calls `check_and_alert` (job `daily_reconcile`, alert on any nonzero difference); `GET /admin/health` serves the latest ledger row as `reconciliation` instead of a per-request `count(*)`; `app/main.py` opens API connections via `connect(canonical_only=True)` and a `LegacyReadRefused` handler returns 503 `LEGACY_READ_REFUSED` — proven directly: `assert_canonical` accepts `market_intel.mandi_prices` (any case/spacing) and refuses bare, `public.`-qualified and lookalike-schema (`xmarket_intel.`) references. Tests on the final code: `pytest tests/test_market_api.py -q` → 16 passed (79.9 s); `pytest tests/test_phase2_canonicalization.py -q -k Reconciliation` → 5 passed (202.6 s). Post-closeout full suite (supervised job, `logs/full_suite_20261215.log`): **266 passed / 2 failed** — both failures outside story scope: the backfill-SQL pin (test reworked, now 16 passed in 0.11 s) and the Phase 1 promotion backlog with its stale raw-spelling match (see §14; test moved to resolved space, backlog handed to the gated `promote_landed_backlog.py` driver). **Final verification, 2026-12-15 evening (final code):** full suite split into three contention-free parts (a single `pytest tests` exceeds the 20-min command cap) — part A phase-1/phase-2: 80 passed, 1 deselected; part B backfill/features/market_api/phase-3/phase_b/k2: 122 passed (7:48); part C accuracy/admin/crop_view/dashboard/geo/retry: 65 passed (13.6 s) → **267 passed, 0 failed**; the only non-pass is the deselected promotion-backlog pin (20,043 rows, gated `--apply`). Two test-fixture full scans were bounded after the earlier run's timeout errors (`_a_commodity` latest-day indexed probe; `CanonicalGuardTest` counts a `LIMIT 10000` subquery) — `tests/test_market_api.py::CanonicalGuardTest` rerun on final code: 5 passed.
- **NOTES:**
  - One pass counts all three stores (`UNION ALL` of three `count(*)`s) so the daily job adds one canonical-scale scan, not three; the report row is the only write.
  - The read guard is a cursor-level statement scan (`app/canonical.py`): on API connections any `mandi_prices` reference not qualified as `market_intel.` raises before execution. Ingest/script connections keep plain `connect()` because ingestion deliberately reads the legacy table; the exception handler converts the raise into 503 with the error envelope.
  - `test_no_recent_price_data_lists_mandis_without_prices` drifted: it pinned `Rice` as having no report near Kolar (verified 2026-12-12), but Rice began reporting within 100 km of Kolar again from 2026-12-13. The fixture now *selects* a commodity reported on the latest canonical day with no row in 33 days within 100 km of Kolar (index-driven probe, ~30 ms) instead of pinning a name, and asserts the same honesty contract (mandis listed with `price: null`, `no_data: true`, `best` null, explicit warning).
  - Story 1.5 handoff: `reconciliation_log` rows will keep reporting the aggregate store's nonzero difference until `build_aggregates` is repointed off legacy and the store is rebuilt. Ticketed 2026-12-16: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/tickets/story-aggregate-store-rebuild.md` (story 1.5, hitl).
  - **2026-12-16 (traceability):** deferred-work D2 resolved — migration 030 is now named in the story 1.2 ticket file (`story-one-row-per-mandi-day.md`, `context` + `References`); ticket-file edits only, no code change.
  - **Code review round (2026-12-15, all four epic-1 stories; findings F1–F5, 11 rejected):** patched — `db/migrations/033_backtests_accuracy_honest.up.sql` filters the three `backtests` evaluation views by `quality_flag = 'ok' AND actual_price > 0` like the headline live-accuracy view (numerically a no-op today: 0 non-'ok' rows; views only, no data change); `continuity_indicator` and `reconcile.latest` now return `ok: true` on success (failure paths already returned `{"ok": false, "error"}`); new pins cover the daily-job observability wiring, the top-200 ≤200-row/unique-rank shape, the `ok` flags and the 033 filters. Rerun on final code: accuracy/ingestion-retry/market_api 40 passed (8.1 s); canonicalization `-k "Reconciliation or IdentityWritePath or GapClassifier or Provenance"` 19 passed (261.1 s, live reconciliation test included). Deferred: `unclassed_gap_days` reads 0 until the gated ledger rebuild; migration 030 has no covering ticket (see `_bmad-output/initiative-fpi-multihorizon/deferred-work.md`). Contract updated: `docs/market-intelligence/04-API-CONTRACT.md` documents the `ok` flag.

## Story 1.5 — aggregate store rebuilt from the canonical store (epic-data-truth), 2026-12-16

- **STATUS:** APPROVED - implemented (code + tests; the `--apply` bulk write is NOT run yet — waits on the user's written approval)
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — `app/phase1/build_aggregates.py`, `build_masters.py`, `dq.py` now read only `market_intel.mandi_prices` (grep: no bare/`public.` `mandi_prices`, no legacy column refs); `scripts/rebuild_aggregates.py` dry run (18.9 s, read-only): canonical 31,871,470 rows (2020-01-01..2026-12-16) vs store 8,136,925 rows / 8,422,476 observations (difference -23,448,994), coverage gaps before rebuild `{commodities: 4, states: 1, markets: 1883}`; `pytest tests/test_phase1_aggregates.py -q` → 12 passed in 21.89s (fixtures moved to canonical + 6 new rebuild tests); `pytest tests/test_features.py -q -x` (statement_timeout 180s) → **41 passed in 1110.48s (18:30)**, exit 0, on the dual canonical+legacy fixtures. Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/tickets/story-aggregate-store-rebuild-plan.md`.
- **NOTES:**
  - `scripts/rebuild_aggregates.py` is dry-run by default (prints JSON, writes nothing); `--apply` runs masters → pair DQ → coverage pre-check → aggregate store → observation-sum post-check in ONE transaction with `SET LOCAL work_mem` (default 1GB, `--work-mem`) and `SET LOCAL statement_timeout = 0`, then `ANALYZE`. A coverage gap or count mismatch raises and rolls back (TRUNCATE is transactional), leaving the old store intact.
  - The store stays at 8.1M rows / 8.4M observations until the user approves the write: `cd services/forecast && .venv/bin/python scripts/rebuild_aggregates.py --apply`; `reconciliation_log` keeps reporting the aggregate-store difference until then.
  - `tests/test_features.py` fixtures seed both `market_intel.mandi_prices` (Phase 1) and legacy `public.mandi_prices` (features raw variety/grade/ingested_at); `features/build.py` still reads raw attrs from legacy — out of scope.

---

## 23. Epic entity-signals — stories 2.1 and 2.2 (epic-entity-signals)

### Story 2.1 — Commodities and mandis become links carrying storability and a maximum eligible horizon

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — `db/migrations/034_geo_district_link.up.sql` **applied after the user's written approval** (up completed, exit 0); `geo_entity` district completeness `6,618 total / 6,618 filled / 0 NULL / 0 blank`; REQ-12 re-checked: `commodity_entity` 368 rows, 0 missing group/storability/max_horizon_days; `pytest tests/test_features.py -q` on the story-2.1 code: **29 passed in 270.75s** (exit 0). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-linked-dimensions-plan.md`.
- **Notes:** dry-run first (rolled-back `UPDATE 6618`), applied only after the user approved in writing per the standing write policy; full suite not run for this SQL-only change (no test references migrations).

### Story 2.2 — Calendar, crop-season, festival, gap-age, arrivals-presence and MSP features join by origin date

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — `db/migrations/035_feature_origin_signals.up.sql` live: the 5 origin-signal columns present on `features.price_features` (first test build applied it, additive DDL only); rolled-back down+up check passed; `pytest tests/test_features.py -q -x` → **34 passed in 401.48s** (exit 0); post-034 rerun 2026-12-16: `pytest tests/test_features.py -q` → **34 passed in 828.15s** (exit 0). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-calendar-arrivals-msp-plan.md`.
- **Open:** the gap ledger is rebuilt (2026-12-16: 8,384,558 runs / 57,814,803 gap-days; `unclassed_gap_days` 308 — see Story 1.3 notes); the aggregate-store half of story 1.5 still waits on its own gated bulk write; the live arrivals feed is empty (`arrivals_present` true count 0); MSP exact-name match covers 7 of 24 MSP commodities.

### Story 2.3 — Weather and futures join by origin date and a leak fails the build

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — migration `db/migrations/036_weather_futures_features.up.sql` applied (exit 0: 9 new `features.price_features` columns, `features.futures_commodity_map` seeded 3 rows; down/up round-trip checked in a rolled-back transaction); `spec.py` weather/futures computable with `FEATURE_VERSION='v4'`, `AS_OF_LAG_DAYS=1`; `features/gate.py` new; `build.py` reads weather/futures at `<= T - SOURCE_LAG` and calls the gate per chunk before COMMIT (report in `feature_runs.params->'leakage_gate'`). Full-file `pytest services/forecast/tests/test_features.py -q` on the final code → **41 passed in 1068.10s**, exit 0; `-k leakage -q` → 4 passed in 364.40s; flagged subset (`-k "test_32 or test_33 or test_34 or test_35 or test_14 or test_18 or test_24"`) → 7 passed, 34 deselected in 326.03s; synthetic ZZ fixtures cleaned up. `lab/ingest_weather.py --dry-run` exit 0 (27 states × 2,541 days, 0 rows written). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-weather-futures-leakage-gate-plan.md` (status: implemented).
- **Gated:** the real NASA POWER load (`lab/ingest_weather.py`, state-level 2020-01-01 → 2026-12-15, ~68.6k rows) still awaits the user's written approval; until it runs the weather columns build as NULL (`futures` features are live against `features.futures_daily`).

## 24. Epic horizon-engine — story 3.1 (epic-horizon-engine)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-17 (accepted — four-lens review, no high/medium defects, ticket done, epic accepted)
- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → **59 passed in 6.91s** (33 pre-existing untouched + 26 new). Live benchmark `.venv/bin/python scripts/horizon_benchmark.py` on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`) → exit 0 in 32.9 s: 12 calendar month-end folds (2025-12-31..2026-11-30, expanding), per-horizon MAPE (median+mean) for all seven horizons 7/14/30/60/90/120/180 × direct_lgbm/naive/seasonal_naive on identical paired points (9/9/7/6/6/8/6 points), evaluated set chosen by the continuity bar — 2 qualified series (Tripura | Sepahijala | Boxonagar | Fish 25/26; West Bengal | Howrah | Ramkrishanpur (Howrah) | Rice 18/26 with every missing month covered by verified upstream gaps), 198 excluded series each named with months and reason. New code: `services/forecast/app/forecasting/horizons.py` (seven direct LightGBM models, target = price at origin + h, features ≤ origin, 45-day request refused naming the supported set, planted future row → `LeakageError`), `app/forecasting/benchmark.py` (folds, bar, paired scoring, `SET LOCAL` INV-9), `scripts/horizon_benchmark.py` (read-only CLI, exit 2 below the bar). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-direct-horizon-models-plan.md` (status: built).
- **NOTES:** the sample is 1–2 series × ≤12 folds — an honest harness, not a quality verdict (naive currently beats the direct models at long leads on this sample; champion selection is story 3.3). Benchmark memory/planner settings are `SET LOCAL` inside the benchmark transaction (INV-9). The CLI uses plain `connect()` (not an API connection): the REQ-10 read guard rejects a pre-existing `series.py` schema probe; every benchmark query reads only `market_intel.mandi_prices`.

## 25. Epic horizon-engine — story 3.2 (epic-horizon-engine)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-17 (accepted — four-lens review, no high/medium defects, ticket done, epic accepted)
- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` → **76 passed in 11.43s** (60 pre-existing untouched + 16 new); `pytest tests/test_phase3_persist.py -q` → **15 passed in 1.00s** on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`; 6 pre-existing + 9 new). Live serve check on a real mandi series (commodity 31 / state 15 / district 177 / mandi 1124, origin 2026-12-11, h=7): served band p10 1370.64 ≤ p50 1384.88 ≤ p90 1445.81; scratch district parent vs 2 children reconciled (difference 0, 0 breaches, bands ordered); scratch ZZPhase3 run deleted (leftover rows 0; `backtests.horizon_forecasts` 0 rows). Quick review applied 3 patches (`serve_many` annotates reconciliation records; serve-path INV-2 test; DDL sentinel comment) — see the plan's Review Triage Log. New code: `app/forecasting/horizons.py` quantile siblings (LightGBM quantile objective at α 0.10/0.50/0.90, `predict_quantiles`, story-3.1 point model unchanged), `app/forecasting/bands.py` (ordered band + completeness, parent-vs-children reconciliation at stated 2 % tolerance, breach report), `app/forecasting/serve.py` (serve_pair/serve_many, `backtests.horizon_forecasts` upsert + read-back), `db/init/011_phase3_baselines.sql` (`horizon_forecasts` table with CHECK `p10 <= p50 <= p90`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-quantile-bands-reconciliation-plan.md` (status: built, review: quick).
- **NOTES:** a pair without a usable ordered band is reported `insufficient_band` and never written; crossed quantiles raise `QuantileOrderError` (verified live — a hand-built crossed scratch band was refused); parent tolerance is the fixed constant `RECON_TOLERANCE_PCT = 0.02` recorded on every reconciliation row; reconciliation never overwrites a child. The served read (`GET /api/v1/forecasts`) is epic-api-contract story 1.

## 26. Epic horizon-engine — story 3.3 (epic-horizon-engine)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-17 (accepted — four-lens review, no high/medium defects, ticket done, epic accepted)
- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` → **89 passed in 12.26s** (76 pre-existing untouched + 13 new); `pytest tests/test_phase3_persist.py -q` → **20 passed in 1.04s** on `127.0.0.1:5433/market_intel` (15 pre-existing + 5 new; preflight `market_intel|2020-01-01|2026-12-16|31871420`). Live selection check on the qualified series `Tripura | Sepahijala | Boxonagar | Fish` (commodity 118 / state 34 / district 575 / mandi 5404, origin 2026-12-16, h=7): folds 2026-08-31..2026-11-30, champion `direct_lgbm` median MAPE 7.9127% vs naive 12.3512% (2 scored folds, 2 obs), served band 22798.89 ≤ 26063.21 ≤ 30220.58; scratch ZZPhase3 registry run coverage 1/1 (share 1.0, 100%) then deleted (leftover 0; `horizon_champions` and `horizon_forecasts` 0 rows). New code: `app/forecasting/selection.py` (champion selection — `series_stats`, `choose_champion` with stated tie order `naive → seasonal_naive → direct_lgbm`, `select_series`, `residual_band`, `served_forecast`, registry `write_champions`/`load_champions`/`champion_coverage`/`coverage_summary`; legacy `top_pairs` unchanged), `db/init/011_phase3_baselines.sql` (`backtests.horizon_champions` registry keyed like `horizon_forecasts`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-out-of-time-champion-plan.md` (status: built).
- **NOTES:** candidates stay the three the 3.1 benchmark scores (`direct_lgbm`, `naive`, `seasonal_naive`); a pair whose best candidate does not beat naive records `baseline_served=true` and a reason naming the losing candidate, and its served point equals `baselines.predict(champion, …)` with an empirical fold-error q10/q90 band clamped at the point; direct-champion bands are the 3.2 quantile band unchanged; champion error is the family's benchmark median MAPE. Coverage joins served pairs to the registry on the same run. Floors/gating remain epic-horizon-policy.

## 27. Epic horizon-policy — story 4.1 (epic-horizon-policy)

- **STATUS:** APPROVED - implemented
- **LAST UPDATED:** 2026-12-16
- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_market_api.py -k horizon -q` → **8 passed, 16 deselected in 1.30s** (7 new + existing `test_horizon_validation`); full file `pytest tests/test_market_api.py -q` → **24 passed in 1.65s**; `pytest tests/test_crop_view.py tests/test_phase_b.py -q` → **24 passed in 9.36s** on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`). Live endpoint probe via TestClient: Wheat 180 → 200 served (scope `no_data`); Wheat 181 → 422 `INVALID_HORIZON: a 181-day horizon exceeds the 180-day advisory cap; supported horizons: 7, 14, 30, 60, 90, 120, 180`; Onion 60 → 200 `unsupported_horizon_for_crop` (error 33.35% exceeds 25% MAPE ceiling, max 30 d, forecast null); Wheat 60 → 200 served; Chili Red 120 → 200 refused (spices_dry 90-day ceiling); Marigold (Calcutta) 60 → 200 refused (class other 30-day ceiling). New code: `services/forecast/app/horizon_policy.py` (`MAX_HORIZON_DAYS=180`, `SUPPORTED_HORIZONS`, `PERISHABLE_CEILING_DAYS=30`, `PERISHABLE_ERROR_CEILING_PCT=25.0`, `classify`, `measured_error`, `evaluate`, `refusal_body`), wired into `GET /api/v1/market/forecast` in `app/main.py` (`days` `ge=1` only; invalid → 422, refused → 200 with `status: unsupported_horizon_for_crop` and `forecast: null`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-policy/tickets/story-horizon-cap-crop-ceilings-plan.md` (status: built).
- **NOTES:** "historical error" is `backtests.v_forecast_accuracy_by_commodity.mape` (evaluated live forecast MAPE; walk-forward `baseline_metrics` is empty in the live DB — 0 rows); commodities with no evaluated error have no error-based refusal (class ceiling still applies); an unresolved commodity fails closed to `other` / `perishable` / 30 days. Error-ceiling check runs before the class-ceiling check so a perishable above 25% names the ceiling and measured error. `config.FPI_HORIZON_DAYS`, `/api/v1/crop-view`, `/api/v1/forecasts` and the docs that still say 30 are unchanged — story 4.2 (REQ-29/30/31) owns floors, config and doc alignment; Phase E consumes the policy in the new contract endpoint.
