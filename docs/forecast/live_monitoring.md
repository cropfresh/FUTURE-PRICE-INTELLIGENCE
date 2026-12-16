# Live monitoring, SLOs and alerting

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-12-15
**STATUS EVIDENCE:** 2026-12-15 (story 1.4) — `db/migrations/032_reconciliation_log.up.sql` applied on the dev DB (log table only, no bulk write); `app/phase2/reconcile.py::report()` measured live (dq-mart difference 0, gap-ledger difference 0, aggregate store reported nonzero until story 1.5's rebuild); `scripts/daily_job.py` records every run and alerts on any nonzero difference (`daily_reconcile`); `/admin/health` serves the latest ledger row as `reconciliation` instead of counting the 31.8M-row store per request; `pytest tests/test_phase2_canonicalization.py -q -k Reconciliation` → 5 passed (202.6 s). 2026-12-15 (story 1.3) — `db/migrations/031_continuity_indicator.up.sql` applied on the dev DB: the SLI is rebuilt on the resolved 4-part identity and backed by `market_intel.continuity_sli_top200` (200 rows, 1 passing, window 26 / required 24); `app/health.py::continuity_indicator` reports the frame with `unclassed_gap_days` (0 while `calendar_gaps` is empty); `pytest tests/test_phase2_canonicalization.py::GapClassifierTests` + the new indicator/ledger DB tests → 9 passed; `scripts/daily_job.py` refreshes the matview with `REFRESH MATERIALIZED VIEW CONCURRENTLY` and reports the indicator, a failure landing in `job_alerts`. 2026-12-14 (story 1.2 + suite repairs) — `db/migrations/027_identity_write_path` applied after a BEGIN/ROLLBACK dry run (table + view created, then committed); `db/migrations/028_data_quality_alias_and_gap_repair` applied twice (idempotent: second run INSERT 1+1, DELETE 0) — 5 commodity spellings aliased (ids 842–846) and the disproved 2025-11-07..28 upstream-gap row removed after a live probe of resource `35985678-0d79-46b4-9ed6-6f13308a1d24` returned `total` 17,112 for Arrival_Date 17/11/2025; `pytest tests/test_phase2_canonicalization.py tests/test_phase_k2_identity.py -q` → 45 passed, 1 failed (`test_quality_mart_covers_every_series`, stale while `gap-repair-2026` writes the store). 2026-12-14 (story 1.1) — `lab/eval_forensics.py` run on the live DB: 559 scored rows, four-field population `pct_error 559 / bias 559 / direction 558 / bucket 559`, residual NULLs `pct_error 0, direction 1 (backfillable), bucket 0`, divergence cause named `statistic` (live mean 18.70% vs backtest median 14.29%) with its reproducing query printed; migration `026_evaluation_bucket_from_lead` applied on the dev DB 2026-12-14 (column now `derived from lead_days`, 0 rows disagreeing) and `lab/eval_forensics.py --verify` → 7/7 assertions pass; `pytest tests/test_accuracy_gates.py tests/test_phase_b.py -q` → 19 passed. Earlier 2026-12-14 — `forecast_evaluations` holds 142 scored rows for `forecast_for_date = 2026-12-13` with `pct_error`, `direction_correct` and `bias_error` all non-NULL; `db/migrations/025_evaluation_integrity_repair.up.sql` creates `public.v_live_accuracy_by_horizon`, `public.v_accuracy_claim_check` and `market_intel.v_series_continuity_sli`; `services/forecast/app/health.py::alert` suppresses duplicates for `FPI_ALERT_DEDUPE_HOURS` (default 12).

## What runs daily

After ingestion, the daily job (`scripts/daily_job.py` → `app/forecasting/engine.py`)
compares every served forecast with the reported arrival price once the actual
arrives:

- match on `(commodity, mandi, forecast_for_date)`; one issuing run per key
- per row: `pct_error`, `signed_pct_error`, `direction_correct`, `lead_days`
  (true distance from the run's `data_cutoff_date`, never the horizon label),
  `bias_error` = actual − predicted, `bias_pct`
- store in `market_intel.forecast_evaluations`; an upsert keyed on
  `(commodity, mandi, forecast_for_date, horizon_days, model)` keeps re-runs
  idempotent
- rows whose forecast was issued inside the evaluation window are flagged
  `quality_flag = 'lookahead'` and excluded from accuracy claims

Aggregates:

- `public.v_live_accuracy_by_horizon` — MAPE / median / bias per
  `horizon_bucket`; the bucket follows the **true lead** (`lead_days`), with
  labels `0`, `1-3`, `4-7`, `8-14`, `15-30`, `31+` (NULL when the lead is
  unknown). Migration `026_evaluation_bucket_from_lead` rewrites the stored
  generated column from `horizon_days` to `lead_days` (`ALTER COLUMN ... SET
  EXPRESSION`, PostgreSQL 17+); its down file restores the 023 expression.
- `market_intel.evaluation_quality_log` — one row per daily run with the share
  of scored rows carrying all four fields (OKR-2), written by
  `app/health.py::record_field_population`; a missing 026 raises a warning
  alert instead of stopping the job
- `public.v_accuracy_claim_check` — mean vs median, sample size, and whether a
  claimed accuracy is supported by the rows behind it
- `GET /api/v1/accuracy/summary` — the API view of the same numbers
  (scored rows only, mean **and** median, corrected bias sign, `freshness_ok`)
- `market_intel.v_series_continuity_sli` (+ the materialized
  `market_intel.continuity_sli_top200` the daily job refreshes) — the OKR-3
  indicator: the 200 busiest series on the resolved identity, months covered
  against the 24-of-26-month bar, reported per daily run as
  `continuity` (pass share, residue, worst series) and served by
  `GET /admin/health`
- `market_intel.reconciliation_log` (`db/migrations/032_reconciliation_log`) —
  one row per `reconcile.report()` run: the canonical row count and, per store
  (data-quality mart, aggregate store, gap ledger), its count, the canonical
  count it must explain, the difference and `reconciled`. The daily job records
  it and alerts on any nonzero difference; `/admin/health` serves the latest
  row as `reconciliation` instead of counting the 31.8M-row store per request

## SLOs

Each SLO has one measurement query and one alert. Breaches are recorded in
`job_alerts` (severity `error` for data loss/outage, `warning` for drift) and
surface at `GET /admin/health`; the dashboard reads the same table.

| SLO | Target | Measured by | Alert |
|---|---|---|---|
| Ingest freshness | `max(arrival_date) >= today - 1` on a normal working day | `SELECT max(arrival_date) FROM market_intel.mandi_prices` | `data_health` — `stale` |
| Series continuity | largest hole between arrival dates ≤ 14 days | `data_health` / `v_series_continuity_sli` | `data_health` — `gap_alert` |
| Top-200 continuity (OKR-3) | each of the 200 busiest series covers ≥ 24 of the last 26 months | `continuity_sli_top200` via `/admin/health` `continuity` | `daily_job` alert when the refresh or the report fails |
| Store reconciliation (REQ-08) | difference 0 for the data-quality mart and the gap ledger; the aggregate store until story 1.5's rebuild repoints it | `market_intel.reconciliation_log` latest row via `/admin/health` `reconciliation` | `daily_job` → `job_alerts` naming the store, its count, the canonical count and the difference |
| Serving availability | at least 1 pair forecast per daily run; ≥ 90 % of gate-passing pairs | `daily_job` output `forecasts.pairs_forecast` | `daily_job` — "serving SLO breach: 0 forecasts issued" |
| Evaluation coverage | ≥ 80 % of yesterday's served forecasts have a scored row | `forecast_evaluations` vs `price_forecasts` for `forecast_for_date = today - 1` | `daily_job` records `evaluations_yesterday` |
| Evaluation integrity | 0 % NULL `pct_error` / `direction_correct` / `bias_error` on scored rows | same table | `lab/eval_forensics.py --verify` |
| Four-field population (OKR-2) | share of scored rows carrying `pct_error`, `bias_pct`, `direction_correct`, `horizon_bucket` recorded per daily run | `market_intel.evaluation_quality_log` | `daily_job` warning when the log write fails |
| Alert hygiene | ≤ 1 identical alert per `(job, severity, message)` per 12 h | `job_alerts.created_at` | `alert()` suppression itself |

Measurement checks:

```sql
-- serving + evaluation coverage for yesterday
SELECT
  (SELECT count(*) FROM price_forecasts WHERE forecast_for_date = current_date - 1)
    AS forecasts_for_yesterday,
  (SELECT count(*) FROM forecast_evaluations WHERE forecast_for_date = current_date - 1)
    AS scored_for_yesterday;

-- integrity: must return 0
SELECT count(*) FROM forecast_evaluations
 WHERE quality_flag = 'ok'
   AND (pct_error IS NULL OR direction_correct IS NULL OR bias_error IS NULL);

-- continuity (OKR-3): top-200 series failing the 24-of-26 bar, read from the
-- matview the daily job refreshes (the raw view scans the whole store)
SELECT rank, commodity_name, market_name, months_present, months_spanned,
       meets_continuity_slo
  FROM market_intel.continuity_sli_top200
 WHERE NOT meets_continuity_slo
 ORDER BY months_present ASC LIMIT 20;
```

## Alert routing and damping

`app/health.py::alert(conn, job, message, severity, context, dedupe_hours)`
writes to `job_alerts` and returns whether a row was written. It suppresses an
identical `(job, severity, message)` while one is younger than
`FPI_ALERT_DEDUPE_HOURS` (default 12, `0` disables). A healthcheck that runs
every 15 minutes therefore stores one row per warning per half-day instead of
96, without hiding a different warning or a new failure.

Routing today: `GET /admin/health` (aggregates, public) and the dashboard.
Nothing pages a human — see "Open gaps" below.

## Runbook

**Freshness breach (`stale`)**
1. `SELECT max(arrival_date) FROM market_intel.mandi_prices;` — if it lags,
   the feed did not land.
2. Run `scripts/daily_collect.py` for the missing day manually; the source
   (data.gov.in) holds only the current day, so a missed day cannot be fetched
   later — record it in the gap ledger instead.
3. Confirm `market_intel.daily_import_log` has a `success` row for the rerun.

**Gap breach (`gap_alert`)**
1. `SELECT rank, commodity_name, market_name, months_present, months_spanned
   FROM market_intel.continuity_sli_top200 WHERE NOT meets_continuity_slo
   ORDER BY months_present LIMIT 20;` — a short `months_spanned` marks a young
   series; a long one with few `months_present` marks holes.
2. If the hole is upstream, backfill it with
   `python -m lab.backfill_history --from <d1> --to <d2>` (long; it writes per
   day and is resumable) and then rebuild the marts.
3. A hole inside `MAX_ORIGIN_GAP_DAYS` is normal; a pair with a larger hole is
   withheld from serving by design (`engine.gate_reason`).

**Serving SLO breach (0 forecasts)**
1. Read the `daily_job` output: `pairs_skipped` (not enough usable history) vs
   `pairs_gated` (`model_selection.mape > GATE_MAPE`).
2. `SELECT count(*) FROM model_selection WHERE mape > 0.12;` — a spike means
   the gate is rejecting everything and the backtest needs a rerun.
3. `pairs_skipped` spikes are a data problem (holes), not a model problem:
   `forecast_series` withholds a pair when its last origin is older than
   `MAX_ORIGIN_GAP_DAYS` (14) or the 90-day window holds fewer than
   `MIN_OBS_90D` (20) rows — fix the feed, then rerun the daily job.

**Evaluation integrity failure**
1. `python -m lab.eval_forensics` — the full audit: four-field population with
   residual NULLs, unscored past-due forecasts, bucket drift, mean/median
   divergence, and one **named cause** with the query that reproduces it.
2. `python -m lab.eval_forensics --repair` — dry run: prints the exact row
   counts the write would change and writes nothing (everything runs inside a
   rolled-back transaction).
3. `python -m lab.eval_forensics --repair --apply` — the write; per the standing
   write policy this needs the user's approval first. Then `--verify` must pass
   all assertions (bucket follows the true lead, bias sign, look-ahead flags,
   unique key, claim-check ratio).
4. `--show-sql` prints every audit query; `--json out.json` dumps the audit.

## Incident record: 2026-12-14

- The 18:07 IST daily run issued **0 forecasts** (121 pairs skipped for
  insufficient usable history, 179 gated at `mape > 0.12`) while the same run's
  backtest reported 231/300 pairs passing the gate. No alert was raised: the
  run exited 0 because nothing threw.
- Cause: the April–November 2026 data hole leaves fewer than `MIN_OBS_90D = 20`
  observations inside the 90-day origin window, so gate-passing pairs fail the
  series check and the rest fail the gate. The backfill running as
  `gap-repair-2026` fills that window; serving recovers as it lands.
- Two defects fixed: the daily job now raises a `serving SLO breach` error when
  it issues nothing, and `alert()` suppresses duplicate warnings (4 identical
  `data_health` rows had already been written that day).
- Earlier failure, 2026-12-13: `daily_job` died with
  `UndefinedColumn: column "commodity" does not exist` from
  `series.load_daily_actuals`, which selected legacy column names from
  `market_intel.mandi_prices`; fixed to `commodity_name AS commodity,
  market_name AS mandi`.

## Ingest identity and duplicate ledger (027, 2026-12-14)

The write path (`app/ingestion/datagov.py`) now refuses, rather than files, a
market spelling that neither identity map knows, and records every landing row
whose business key was already held.

- **Refused spellings** — daily log lines `N market spelling(s) that no identity
  map knows` list the (state, spelling, rows). The fix is an alias row, then a
  replay of that day:
  ```sql
  SELECT * FROM market_intel.market_alias WHERE state_name = :state AND raw_name = :spelling;
  -- or, for the map the store's trigger reads:
  SELECT * FROM public.location_alias WHERE kind='market'
    AND state_norm = public.fpi_norm(:state) AND norm_key = public.fpi_norm(:spelling);
  ```
  2026-12-14: the weekly cohort (67 spellings / 301 rows, plus 19 spellings / 64
  rows in today's snapshot) was curated by
  `db/migrations/029_market_spelling_curation.{up,down}.sql` — one rule
  (decoration tokens stripped, match on the stripped base; alias if a same-state
  market normalises to it, otherwise the spelling becomes its own market), 47
  aliases and 39 identity markets across `market_alias` + `location_alias`.
  Census after: **0 unresolved spellings** on 2026-12-07..14. A new unknown
  spelling starts refusing rows again from the next feed day; the census query
  in `UnresolvedSpellings` is the daily watch.
- **Name conflicts** — `the two identity maps name differently` lines mean
  `location_alias` (what the store keeps) and `market_alias` disagree about one
  market. Not a write error; the alias owner settles it.
- **Duplicate ledger** — one row per refused landing row, with the prices it
  carried and the row that kept the key:
  ```sql
  SELECT reason, count(*), max(decided_at) FROM market_intel.ingest_dupe_log
   WHERE arrival_date = :day GROUP BY 1;
  -- price disagreements are the ones to read:
  SELECT * FROM market_intel.ingest_dupe_log
   WHERE reason = 'price_differs' ORDER BY decided_at DESC LIMIT 50;
  ```
- **Provenance** — which source files backed a kept row. Query it by `kept_id`
  or a narrow slice; the view is over the whole 28M-row table and a full scan
  exceeds a 90 s statement timeout:
  ```sql
  SELECT * FROM market_intel.v_mandi_prices_provenance WHERE kept_id = :id;
  ```

## Open gaps

- **No human paging.** Alerts land in `job_alerts` and the dashboard only; an
  unattended outage is visible but not pushed.
- **Schema bootstrap.** CI builds from `db/init` up to `012`; migrations `013`
  and later (including `025` and `026`) are not applied there, so the DB-backed
  tests in `tests/test_accuracy_gates.py` run only against a database that has
  those migrations. Applying migrations in CI is a real ticket, not a green run.
- **Live window.** No pair has 2 weeks of continuously evaluated live rows yet;
  all gate-passing pairs stay "backtest-validated, live monitoring in progress".
