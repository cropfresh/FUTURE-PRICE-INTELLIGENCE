# Data quality runbook

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** `services/forecast/scripts/data_quality.py` run 2026-11-25 (exit 1: real 2026 gap detected before backfill; duplicate-key warning 3,275 groups documented below); `scripts/sql/gap_report.sql`.

## Daily checks

`services/forecast/scripts/data_quality.py` (run by the daily job; standalone
usage: `.venv/bin/python scripts/data_quality.py`). Read-only against
`mandi_prices`; findings are written to `market_intel.pipeline_alerts`.

| Check | Severity | Meaning |
|---|---|---|
| `data_gap` | error if > 3 days, else warning | calendar dates with zero rows |
| `duplicate_business_keys` | warning | (commodity, market, variety, grade, date) appearing more than once |
| `invalid_prices` | error | NULL / non-positive modal_price, negative min/max |
| `max_below_min` | warning | max_price < min_price rows |
| `negative_arrivals` | warning | arrivals_tonnes < 0 |
| `price_jump` | warning | day-over-day median move above `--max-jump-pct` (default 300%) |

Exit code 1 on any error-severity finding, so cron/CI fail loudly.

Ingestion failures, "no new data for 2 days", and forecast-generation failures
are recorded by the daily job in `job_alerts` (FPI-003) with the same
error/warning convention.

## Gap report

```
psql "$DATABASE_URL" -f scripts/sql/gap_report.sql
```

Lists every date from 2020-01-01 to today with zero rows, summarised by year.

## The April–November 2026 gap (investigated 2026-11-25)

- **What happened:** rows stop at 2026-04-21 and resume with the live
  data.gov.in feed on 2026-11-25.
- **Source investigation:** the upstream HuggingFace dump
  (`mandi-india-daily-prices-2001-2026`) itself contains 0 rows for
  2026-04-22 → 2026-11-18 (its 2026 parquet has 106 distinct days, ending
  2026-04-21). The data.gov.in rolling feed carries only the latest day.
  **The missing dates do not exist in either source and cannot be backfilled
  retroactively.** Per-year row counts in our DB match the parquets exactly,
  so nothing was dropped on our side.
- **Mitigation:** gap is documented and flagged (data_quality/gap_report),
  the daily job catches up automatically, and forecasts over gap-affected
  series are labelled with `data_cutoff_date` so staleness is visible.
- **Prevention:** the in-container scheduler (06:30 IST) now runs without
  depending on the laptop, and the daily job re-fetches the last 3 days.

## Duplicate business keys

The 3,275 duplicate (commodity, market, variety, grade, date) groups are
legitimate source records (same mandi-day reported with different
variety/grade detail). The shared series loader aggregates them by the
documented rule (vwap/mean); the raw rows are never deduped destructively.

## Correcting bad rows

Never delete or truncate by hand. Corrections go through the source (parquet
or feed) with `ON CONFLICT DO NOTHING` upserts; if a row must be fixed in
place, do it in a transaction with a `pg_dump` backup taken first
(`backup.sh`) and record it in `market_intel.pipeline_alerts`.
