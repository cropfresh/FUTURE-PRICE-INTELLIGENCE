# Daily collect — manual mandi price import with automatic catch-up

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** 2026-11-25 16:22–16:30 — two consecutive runs of `./scripts/daily_collect.sh` (exit 0): run 1 upserted 14,077 feed records + 9 consolidated (14,086 rows for 2026-11-25, "TODAY IMPORTED"); run 2 inserted 0 (idempotent). `SELECT count(*) FROM market_intel.mandi_prices` = 28,219,111. Fix during verification: `INGEST_STATES=ALL` in `.env` was parsed as a literal state filter and dropped every feed record; `ALL`/empty now mean "no state filter".

## Why

The old import was a schedule (docker-compose `scheduler` service, 06:30 IST, writing `public.mandi_prices`). The laptop is not always on at 06:30, so days were missed, and the rows never landed in the curated `market_intel.mandi_prices` table that holds the 2020–2026 history. This command now updates the curated table; the forecast service keeps its own `public.mandi_prices` current through `deploy/local/fpi-cron.sh` (22:00 IST, see below).

## How to run

```bash
cd ~/Projects/Ai\ Model
./scripts/daily_collect.sh
```

That is the whole daily operation. It is safe to run any time, any number of
times — it never creates duplicates.

Useful variants:

```bash
./scripts/daily_collect.sh --dry-run          # show what would be fetched, write nothing
./scripts/daily_collect.sh --from 2026-05-01  # force a specific catch-up start date
./scripts/daily_collect.sh --skip-consolidate # skip the one-time public-table copy
```

## What one run does

1. **Database check** — verifies Postgres on port 5433 is reachable; if not,
   starts the permanent cluster: `pg_ctl -D pgdata -l logs/postgres.log start`.
   It also refuses to run if the data directory is on tmpfs.
2. **FEED phase** — pages the whole data.gov.in feed. The feed carries only the
   latest day's records (its date-filter parameters are ignored by the API),
   so the command pages everything and keeps the records whose `arrival_date`
   is in the fetch window: `max(arrival_date)+1 .. today`, but never older than
   `today-3`, so late-published or corrected rows for the last 3 days are
   re-fetched. Prices are stored as NUMERIC, names trimmed, empty strings kept
   (matching the curated table's convention), missing prices stay NULL.
   `source_file = daily_YYYY-MM-DD`. Upsert: values are updated only when a
   price actually changed, otherwise the row is skipped.
3. **PARQUET phase (catch-up)** — for dates older than the live feed window
   (`window start .. today-4`), it reads the HuggingFace yearly parquets
   (`mandi_daily_YYYY.parquet`, cached under `services/forecast/downloads/`,
   downloaded on demand) and inserts every missing row with
   `ON CONFLICT DO NOTHING` and the parquet filename as `source_file`. This
   recovers days missed while the laptop was off. Note: the upstream snapshot
   is published with a lag — it stopped at 2026-04-21 as of 2026-11-25 — so
   gap-report holes newer than the snapshot stay until the source refreshes;
   they are visible, never silently filled.
4. **CONSOLIDATE phase (once)** — copies any `public.mandi_prices` rows that
   are missing from `market_intel.mandi_prices` across
   (`source_file = migrated_public_<source>`). The old table is never
   modified, dropped or truncated.
5. **Log** — one row per run in `market_intel.daily_import_log`
   (window, rows fetched/inserted/skipped, status, error). Progress per phase
   and per year lives in `market_intel.daily_import_state`, so an interrupted
   run resumes instead of starting over. Failed downloads retry 3 times with
   backoff, then log and continue.
6. **Report** — prints today's date vs the latest `arrival_date`, rows
   inserted this run, rows/commodities/markets for today, the gap report
   (dates with 0 rows since 2020-01-01), per-year totals, and ends with
   `TODAY IMPORTED` or `TODAY NOT YET PUBLISHED`.

"No data published yet for today" is a normal outcome, not an error — the next
run picks it up.

## Reading the output

- `TODAY IMPORTED` — rows for `CURRENT_DATE` are in the curated table.
- `Missing dates` — real holes in the history. Holes newer than the HF
  snapshot's last date mean the archive has not published them yet.
- `daily_import_log`:

```sql
SELECT * FROM market_intel.daily_import_log ORDER BY run_id DESC LIMIT 5;
```

## Where things live

| What | Where |
|---|---|
| Command | `scripts/daily_collect.sh` → `scripts/daily_collect.py` |
| Log file | `logs/daily_collect.log` |
| Run log table | `market_intel.daily_import_log` |
| Resume state table | `market_intel.daily_import_state` |
| Gap report SQL | `scripts/sql/003_gap_report.sql` |
| Compat view (old column names over curated data) | `public.mandi_prices_curated` (`scripts/sql/004_compatibility_view.sql`) |

## Relationship to the forecast scheduler

The docker-compose `scheduler` service was disabled on 2026-11-25 and then
re-enabled for FPI-003: it runs `scripts/scheduler.py` → `scripts/run_daily.sh`
at 22:00 IST (`FPI_RUN_HOUR_IST`) inside the API image and writes
`public.mandi_prices` for the forecast service. On this laptop the equivalent
runs from crontab via `deploy/local/fpi-cron.sh daily` (also 22:00 IST). Both
paths use the same data.gov.in feed but different tables, so they do not
conflict. The old write path in `app/ingestion` and the `/admin/ingest/mandi`
endpoint still work and still write `public.mandi_prices`.
