# AGENTS.md — CropFresh Market Intelligence (Future Price Intelligence)

Working rules for AI agents and contributors in this repository.

## 0. Data source — non-negotiable (2026-12-16)

Every read, build, test, backtest, training run and forecast uses **only the permanent CropFresh database**, `postgres://cropfresh@127.0.0.1:5433/market_intel` on the durable `pgdata/` cluster. It holds the full 2020–2026 archive — 2020-01-01 up to the present (31,861,955 `mandi_prices` rows, max `arrival_date` 2026-12-16, checked 2026-12-16).

- **Never** use any other database, connection string, seed file, fixture, sample, mock, synthetic, truncated or external source for reads, builds, evaluation or training. The compose `db` service (port 5432) and `scripts/ci_seed.py` are throwaway dev/CI scaffolding only — never a training, backtest or evaluation source.
- **Preflight before any data work** — run and confirm the output starts with `market_intel|2020-01-01|`:

  `psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -Atc "select current_database(), min(arrival_date), max(arrival_date), count(*) from market_intel.mandi_prices"`

  If the connection fails, `current_database()` is not `market_intel`, `min(arrival_date)` is not `2020-01-01`, or the range/count does not match the live archive, stop — do not substitute another database or dataset.
- **Train on that database's data only** — no truncated or synthetic training window (also §6 rule 7).
- If a task appears to need a different database or dataset, stop and ask the user in writing.

## 1. Source of truth

The canonical documentation lives in `docs/market-intelligence/`:

- `01-TECH-STACK.md` — stack decisions
- `02-ARCHITECTURE.md` — components and data flow
- `03-DATA-MODEL.md` — tables and indexes
- `04-API-CONTRACT.md` — API endpoints
- `05-TICKET-FPI-001.md` — implementation ticket
- `06-TICKET-FPI-002.md` — location-aware crop view (FPI-002)
- `07-TICKET-FPI-003.md` — honest score, data health, hosting readiness (FPI-003)
- `PLAN.md` (project root) — live status of implemented work

If code and docs disagree, check `PLAN.md` first (it carries the latest verified status), then raise the discrepancy instead of silently picking a side.

## 2. STATUS vocabulary

Every planning/status document must carry three fields at the top:

- **STATUS** — one of: `PROPOSED`, `APPROVED (documents only)`, `APPROVED - implemented`, `SUPERSEDED`. Do not invent new states.
- **LAST UPDATED** — the date of the last substantive edit (YYYY-MM-DD).
- **STATUS EVIDENCE** — one or two lines stating exactly what was checked (command, query, or file) and the observed result, with the date. A status without evidence is a claim, not a status.

Example in use: `**STATUS:** APPROVED - implemented (see 05-TICKET-FPI-001.md, STATUS: IN PROGRESS)`.

## 3. Scope control

- Change only the files the current task names. Anything else: propose, don't do.
- Never delete a file without explicit approval. Superseded docs move to `docs/archive/`.
- Do not change application code while doing a documentation pass, and vice versa, unless the task says so.
- Keep the module single-service: no new cloud services (see §6).

## 4. Plan conflict check

Before starting work on a task:

1. Read `PLAN.md` and `docs/market-intelligence/05-TICKET-FPI-001.md`.
2. If your planned change conflicts with a documented decision or an in-progress ticket item, stop and reconcile: update the doc/ticket or get approval to deviate.
3. Note in the end-of-task report any conflict you found and how you resolved it.

## 5. Documentation hygiene

- Update the relevant doc in the same change that makes it stale — code PRs include their doc edits.
- Outdated documents are archived to `docs/archive/` with a `SUPERSEDED` status and a pointer to their replacement; never deleted without approval.
- Every doc keeps its STATUS / LAST UPDATED / STATUS EVIDENCE block current (§2).

## 6. Project rules

1. **Advisory-only pricing.** Price intelligence is supporting data. It never alters settlement, the 0% farmer commission, the 4–8% platform margin, or payment logic.
2. **Stale data is flagged, never hidden.** Reported prices always carry `arrival_date` and are never shown as "live". If a job fails, the API serves the last known forecast with `stale: true` and its `generated_at` date.
3. **No new cloud services.** Local/dev runs on TimescaleDB via Podman compose; object storage is MinIO-compatible — via the `docker.io/pgsty/silo` drop-in image since `minio/minio` left Docker Hub (Sep 2026). S3/managed services only when the platform team moves to prod.
4. Secrets (e.g. the data.gov.in API key, `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD`, `ADMIN_API_TOKEN`) come from environment variables / `.env`, never code and never inline in `docker-compose.yml` (FPI-003 interpolates them). Dev-only credentials must be clearly named as such (e.g. `cropfresh-dev-only`).
5. `/admin/*` mutating endpoints require the `X-Admin-Token` header matching `ADMIN_API_TOKEN` (implemented 2026-11-20, fail-closed 503 when unset); `/admin/health` stays public and returns only aggregates.
6. Farmer-facing views must render on low-end phones and low bandwidth; forecast payloads are JSON capped at a 30-day horizon.
7. **One database, one training window (2026-12-16) — see §0.** All reads, builds, tests and model training use only the permanent CropFresh database — `postgres://cropfresh@127.0.0.1:5433/market_intel` on the durable `pgdata/` cluster — which holds the full 2020–2026 archive (2020-01-01 up to the present; 31,861,955 `mandi_prices` rows, max `arrival_date` 2026-12-16). Never read from, restore into, or train on any other database, seed file, fixture or external source; train on that database's data only — no truncated or synthetic training window.

## 7. Real stack (as implemented)

- **Forecast service:** Python 3.12, FastAPI (`services/forecast/`)
- **Dashboard:** Next.js 15, JavaScript, App Router (`services/dashboard/`)
- **Database:** PostgreSQL 16 + TimescaleDB in compose, PostgreSQL 18.7 on the dev `pgdata/` cluster and the cloud image, initialized from `db/init/*.sql`
- **Containers:** `docker-compose.yml` (six services: db, redis, minio→silo, api, scheduler, dashboard — all `restart: unless-stopped`), run with **Podman** (`podman compose -f docker-compose.yml up -d`), not Docker
- **Scheduling:** the compose `scheduler` service runs `services/forecast/scripts/scheduler.py` from the API image at 22:00 IST (`FPI_RUN_HOUR_IST`; 22:00 because data.gov.in resets its snapshot at ~08:30 IST and only holds the current day); on the dev laptop `deploy/local/fpi-cron.sh` is installed in cron (daily 22:00, backup 02:00, healthcheck every 15 min, `@reboot catchup` for missed runs) against the `pgdata/` cluster
- **Accuracy:** `forecast_evaluations` scores stored forecasts against the reported daily aggregate; `db/init/012_forecast_accuracy.sql` adds the idempotent unique index and the `backtests.v_forecast_*` MAPE/MAE views; `scripts/accuracy_report.py` prints the per-commodity table (also appended to the daily log)
- **Multi-horizon models (epic-horizon-engine, story 3.1):** `app/forecasting/horizons.py` serves exactly 7/14/30/60/90/120/180 days via one direct LightGBM model per horizon (target = price at origin + h; features only from observations and calendar dates ≤ origin; a planted future row fails with `LeakageError`); `app/forecasting/benchmark.py` scores them against naive/seasonal-naive (`baselines/models.py`, reused verbatim) on identical calendar month-end folds over the continuity-bar evaluated set (every excluded series named; a horizon below the bar fails naming the horizon); run `scripts/horizon_benchmark.py` (read-only; `SET LOCAL` settings per INV-9)
- **Quantile bands + reconciliation (epic-horizon-engine, story 3.2):** `app/forecasting/horizons.py` adds three LightGBM quantile heads per horizon (α 0.10/0.50/0.90, `predict_quantiles`; point model unchanged); `app/forecasting/bands.py` requires ordered P10 ≤ P50 ≤ P90 (crossed → `QuantileOrderError`, missing → `IncompleteBand`, pair not served), checks each parent forecast (district → state → commodity national) against the sum of its children at fixed `RECON_TOLERANCE_PCT = 0.02` and reports breaches with parent name, both values and difference (never smoothed); `app/forecasting/serve.py` writes served bands + reconciliation jsonb into `backtests.horizon_forecasts` (DDL in `db/init/011_phase3_baselines.sql`, CHECK `p10 <= p50 <= p90`)
- **Out-of-time champion selection (epic-horizon-engine, story 3.3):** `app/forecasting/selection.py` picks the lowest median-MAPE candidate per (entity, horizon) from `benchmark.score_series` paired fold rows (candidates `direct_lgbm`, `naive`, `seasonal_naive`; tie order `naive → seasonal_naive → direct_lgbm`), records champion, error, fold set/count, observation count and per-model errors in `backtests.horizon_champions`; a pair whose best candidate does not beat naive is served the baseline (`baseline_served=true`, reason names the losing candidate; served point = `baselines.predict(champion, …)`, empirical fold-error q10/q90 band); `champion_coverage(conn, run_id)` reports the share of served pairs with a champion and names missing pairs; legacy `top_pairs` unchanged
- **Horizon policy (epic-horizon-policy, story 4.1):** `app/horizon_policy.py` caps advisory horizons at 180 days and supports exactly 7/14/30/60/90/120/180; `/api/v1/market/forecast` returns 422 `INVALID_HORIZON` for >180 or unsupported horizons (never clamped), 200 `status: unsupported_horizon_for_crop` with `forecast: null` when a horizon exceeds the crop-class ceiling (`market_intel.commodity_entity.max_horizon_days`, unresolved → `other`/perishable/30 d) or exceeds 30 days while the commodity's measured error (`backtests.v_forecast_accuracy_by_commodity.mape`) is above the 25% perishable ceiling (reason names ceiling and error); `/api/v1/crop-view`, `/api/v1/forecasts`, `FPI_HORIZON_DAYS` and the 30-day docs move in story 4.2 / Phase E
- **Ops (FPI-003):** failures/data-gap alerts land in `job_alerts` and surface at `GET /admin/health`; DB backups via `services/forecast/scripts/backup.sh`
- **Reconciliation (REQ-08, story 1.4):** `app/phase2/reconcile.py` measures daily whether the data-quality mart, the aggregate store and the gap ledger still explain the canonical row count; `market_intel.reconciliation_log` keeps one row per run and `/admin/health` serves the latest as `reconciliation`. Nonzero differences are alerted, never hidden (story 1.5 repointed the Phase 1 masters/DQ/aggregate builders to `market_intel.mandi_prices`; the aggregate store rebuild itself is the gated `services/forecast/scripts/rebuild_aggregates.py --apply`, dry-run by default)
- **Read guard (REQ-10, story 1.4):** API connections use `connect(canonical_only=True)` (`app/canonical.py`), which refuses any `mandi_prices` reference not qualified as `market_intel.mandi_prices` (503 `LEGACY_READ_REFUSED`); ingest endpoints opt out with `canonical_only=False` because ingestion deliberately reads the legacy table
- **CI/CD (2026-12-17):** `.github/workflows/ci.yml` — `forecast-tests` (fresh CI Postgres from `db/init/*.sql` + `scripts/sql/001_create_market_intel_schema.sql`, seeded by `scripts/ci_seed.py` which mirrors rows into `market_intel.mandi_prices`, then `python -m pytest tests -m "not live"` with pytest from `services/forecast/requirements-dev.txt`), `dashboard-build`, `compose-and-dockerfile-lint`; `.github/workflows/cd.yml` — builds/pushes `ghcr.io/cropfresh/fpi-api` + `ghcr.io/cropfresh/fpi-dashboard` after a green `ci` on `main` (`main`, `sha-<12>`) and on `v*` tags (`<version>`, `sha-<12>`, gated by `ci` via `workflow_call`) plus a GitHub release; `main` ruleset blocks force-push/deletion and requires a reviewed PR with green checks (see §10); `v*` tags are admin-only and releases wait on the `release` environment reviewer
- Redis and MLflow are planned but not implemented (see `01-TECH-STACK.md`).

## 8. Rule 15 — Documentation map

Rule 15: before finishing any task, confirm the four living documents are consistent with what you just did, and update whichever changed state:

- `docs/market-intelligence/` — module specs and contracts
- `PLAN.md` — implementation status and evidence
- `README.md` — how to run the project
- `AGENTS.md` — this file; the rules agents work under

## 9. End-of-task report format

Finish every task with a report containing, in order:

1. **Files changed** — path + one line each on what changed.
2. **Verification** — the commands run and their real results (never claim a pass you did not run).
3. **Open questions** — anything ambiguous, blocked, or left for a decision.
4. **Conflicts** — plan/doc conflicts found and how they were resolved (§4).
5. **Docs updated** — confirmation of which of the Rule 15 documents were touched or why none were.

## 10. GitHub protection rules — never ignore (2026-12-17)

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-12-17
**STATUS EVIDENCE:** 2026-12-17 — ruleset `main-protection` (PR + Code Owners review, required checks `forecast-tests`/`dashboard-build`/`compose-and-dockerfile-lint`, linear history, CodeQL, no force-push/deletion), ruleset `release-tags` (`v*` creation admin-only), environment `release` requires a reviewer, Actions `selected` + SHA-pinned, CodeQL default setup on. Re-check: `gh api repos/cropfresh/FUTURE-PRICE-INTELLIGENCE/rules/branches/main`.

The GitHub repository enforces the protections below. A coding agent must NEVER
ignore, bypass, weaken or work around them — they apply to every push and every
change to a workflow, ruleset or repository setting:

1. **Never push directly to `main`.** Every change (code, docs, workflows) lands through a pull request that passes the required checks: `forecast-tests`, `dashboard-build`, `compose-and-dockerfile-lint`, plus the CodeQL check.
2. **Never force-push, never delete `main`, never rewrite shared history.**
3. **Never create, move or delete a `v*` release tag** unless the user explicitly asks for a release. Tags are admin-only and the release job waits on the `release` environment reviewer.
4. **Never weaken CI or protection.** Do not remove or rename a job in `ci.yml`, lower permissions, disable a check, edit `.github/workflows/*` to make a failing check pass, unpin an action, or change a ruleset/environment to unblock a merge. Fix the failure; if a test looks wrong, stop and report it.
5. **Never use the admin bypass** (`gh pr merge --admin`, direct API commit to `main`) unless the user explicitly approves that exact merge; report every bypass in the end-of-task report.
6. **Never disable security features** — CodeQL, dependency review, Dependabot alerts, secret scanning push protection.
7. **Never commit secrets.** `.env` stays ignored; the data.gov.in key, database and admin tokens live only in environment variables.
8. **Actions stay pinned to full commit SHAs**; only allowlisted GitHub and verified-vendor actions run (`allowed_actions: selected`). A new action needs the user's approval before it is added.
9. **Merges are squash-only with a conventional-commit title** (`feat:`, `fix:`, `chore:`, `docs:`, `ci:`).

When a rule blocks you, stop and ask the user in writing; do not route around it.
