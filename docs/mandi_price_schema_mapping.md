# Mandi price schema mapping

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** Applied `scripts/sql/001_create_market_intel_schema.sql` on the live dev DB (`psql ... -f`, 2026-11-25); loaded 2020–2026 from the source parquets with `services/forecast/scripts/backfill_market_intel.py`; per-year verification in the task report.

## Source

- Dataset: `sainath017/mandi-india-daily-prices-2001-2026` (Hugging Face, GODL-India licence), yearly parquet files.
- Permanent local copy: `services/forecast/downloads/mandi_daily_<year>.parquet` (inside the project on SSD, never `/tmp`).
- Parquet columns: `State, District, Market, Commodity, Variety, Grade, Arrival_Date (date32), Min_Price, Max_Price, Modal_Price (double), Commodity_Code (int64)`.

## Parquet → `market_intel.mandi_prices`

| Parquet column | Target column | Transformation |
|---|---|---|
| `State` | `state_name` | whitespace collapsed (see below) |
| `District` | `district_name` | whitespace collapsed |
| `Market` | `market_name` | whitespace collapsed |
| `Commodity` | `commodity_name` | `app.ingestion.datagov.canonical_commodity()` (same normaliser as the app) |
| `Variety` | `variety` | whitespace collapsed |
| `Grade` | `grade` | whitespace collapsed |
| `Arrival_Date` | `arrival_date` | none (date32 → DATE) |
| `Min_Price` | `min_price` | double → NUMERIC(12,2) |
| `Max_Price` | `max_price` | double → NUMERIC(12,2) |
| `Modal_Price` | `modal_price` | double → NUMERIC(12,2) |
| `Commodity_Code` | — | dropped (no target column in the contract schema) |
| — | `arrivals_tonnes` | always NULL — the HF dataset carries **no arrivals/tonnage column**; the daily/monthly views' `FILTER (WHERE ... > 0)` treats it as absent |
| — | `source_file` | `mandi_daily_<year>.parquet` (audit provenance per row) |
| — | `loaded_at` | `now()` at insert |

Whitespace collapse: internal runs of whitespace collapsed to one space, ends trimmed. Empty strings are **kept as `''`, not NULL**, for the six text key columns so every column of `uq_mandi_price_record` is non-NULL and `ON CONFLICT DO NOTHING` matches reliably (Postgres treats NULLs as distinct in a unique key, which would break idempotent reloads).

## `market_intel.mandi_prices` ↔ `public.mandi_prices`

`public.mandi_prices` is the app's ingestion/service table (forecast engine, ingestion, crop view). It is **kept as-is** — not dropped, not converted — because the ingestion upsert (`ON CONFLICT (commodity, mandi, arrival_date, variety, grade) DO UPDATE`, `services/forecast/app/ingestion/datagov.py`) cannot run through a view.

| `public.mandi_prices` | `market_intel.mandi_prices` | Note |
|---|---|---|
| `commodity` | `commodity_name` | |
| `mandi` | `market_name` | |
| `state` | `state_name` | |
| `district` | `district_name` | |
| `variety` / `grade` | `variety` / `grade` | |
| `arrival_date` | `arrival_date` | |
| `min_price` / `max_price` / `modal_price` | same | |
| `source` (constant `'data.gov.in'`) | `source_file` (parquet filename) | different provenance models |
| `ingested_at` | `loaded_at` | not copied; each table's own insert time |

Dedup difference: the public table's unique key `(commodity, mandi, arrival_date, variety, grade)` omits district, so rows from same-named markets in different districts collapse (e.g. 2020: 3,548,476 public rows vs 3,548,553 in the source). `market_intel.mandi_prices` keys on state+district+market+commodity+variety+grade+date+source_file and therefore preserves district-level rows. The two tables are independent copies; neither is derived from the other.

## Views

- `market_intel.v_mandi_daily_prices` — one row per state/district/market/commodity/variety/grade/day.
- `market_intel.v_mandi_monthly_prices` — monthly rollup of the daily view.
- `market_intel.v_mandi_seasonal_prices` — monthly rollup joined to `market_intel.crop_seasons` on `lower(commodity_name) = lower(crop_name)`.

One deliberate deviation from the spec SQL: the seasonal join's
`EXTRACT(MONTH FROM p.month_start) BETWEEN s.start_month AND s.end_month`
can never match a wrap-around season (Rabi Oct–Feb ⇒ `BETWEEN 10 AND 2` is false for Nov–Feb), silently dropping those months. The view instead matches `(start <= end AND month BETWEEN start AND end) OR (start > end AND (month >= start OR month <= end))`.
