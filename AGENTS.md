# AGENTS.md — CropFresh Market Intelligence (Future Price Intelligence)

Working rules for AI agents and contributors in this repository.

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

## 7. Real stack (as implemented)

- **Forecast service:** Python 3.12, FastAPI (`services/forecast/`)
- **Dashboard:** Next.js 15, JavaScript, App Router (`services/dashboard/`)
- **Database:** PostgreSQL 16 + TimescaleDB in compose, PostgreSQL 18.7 on the dev `pgdata/` cluster and the cloud image, initialized from `db/init/*.sql`
- **Containers:** `docker-compose.yml` (six services: db, redis, minio→silo, api, scheduler, dashboard — all `restart: unless-stopped`), run with **Podman** (`podman compose -f docker-compose.yml up -d`), not Docker
- **Scheduling:** the compose `scheduler` service runs `services/forecast/scripts/scheduler.py` from the API image at 22:00 IST (`FPI_RUN_HOUR_IST`; 22:00 because data.gov.in resets its snapshot at ~08:30 IST and only holds the current day); on the dev laptop `deploy/local/fpi-cron.sh` is installed in cron (daily 22:00, backup 02:00, healthcheck every 15 min, `@reboot catchup` for missed runs) against the `pgdata/` cluster
- **Accuracy:** `forecast_evaluations` scores stored forecasts against the reported daily aggregate; `db/init/012_forecast_accuracy.sql` adds the idempotent unique index and the `backtests.v_forecast_*` MAPE/MAE views; `scripts/accuracy_report.py` prints the per-commodity table (also appended to the daily log)
- **Ops (FPI-003):** failures/data-gap alerts land in `job_alerts` and surface at `GET /admin/health`; DB backups via `services/forecast/scripts/backup.sh`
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
