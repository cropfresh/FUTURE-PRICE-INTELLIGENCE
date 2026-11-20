# FUTURE PRICE INTELLIGENCE — DATA MODEL

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** APPROVED (documents only — no code written yet)

---

## 1. Tables (PostgreSQL + TimescaleDB)

### 1.1 `mandi_prices` (hypertable)
Historical + current reported mandi prices from data.gov.in.

| Column | Type | Notes |
|---|---|---|
| commodity | text | normalized commodity name |
| mandi | text | market name |
| state | text | |
| district | text | |
| variety | text | nullable |
| grade | text | nullable |
| arrival_date | date | the date the price was REPORTED — never shown as "live" |
| min_price | numeric | ₹/quintal |
| max_price | numeric | ₹/quintal |
| modal_price | numeric | ₹/quintal |
| source | text | default `data.gov.in` |
| ingested_at | timestamptz | |

Unique index: `(commodity, mandi, arrival_date)` — makes the daily sync idempotent.

### 1.2 `futures_prices`
Exchange-traded contract prices from NCDEX. These are market-traded contract prices, **not** predictions of what farmers receive at local APMCs — kept in a separate table to enforce that distinction.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| exchange | text | `NCDEX` |
| contract_expiry | date | expiry month of the futures contract |
| price | numeric | ₹/quintal (closing price) |
| trade_date | date | |
| source | text | `NCDEX-bhavcopy` |

Unique index: `(commodity, contract_expiry, trade_date)`.

### 1.3 `price_forecasts` (hypertable)
Output of the forecasting jobs.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| mandi | text | |
| forecast_for_date | date | the future date being predicted |
| horizon_days | int | 1..30 |
| forecast_price | numeric | ₹/quintal |
| ci_low / ci_high | numeric | confidence interval |
| model | text | `sarima` / `ets` / `lightgbm` / `angrau-amic` |
| model_version | text | |
| historical_accuracy | numeric | measured MAPE (MLflow), e.g. 0.865–0.964 |
| generated_at | timestamptz | |
| stale | boolean | true if generated_at is old / job failed |

Unique index: `(commodity, mandi, forecast_for_date, generated_at)`.

### 1.4 `forecast_evaluations`
Yesterday's forecast vs actual — closes the accuracy loop.

| Column | Type | Notes |
|---|---|---|
| commodity | text | |
| mandi | text | |
| forecast_for_date | date | |
| forecast_price | numeric | |
| actual_price | numeric | modal price as reported |
| abs_error | numeric | |
| model | text | |
| evaluated_at | timestamptz | |

### 1.5 `amic_bulletins` (metadata only; PDFs in object storage)

| Column | Type | Notes |
|---|---|---|
| bulletin_id | uuid | |
| s3_key | text | object storage path |
| published_period | text | e.g. `kharif-2026-pre-harvest` |
| crops_covered | text[] | max 11 AMIC crops |
| uploaded_by | text | |
| uploaded_at | timestamptz | |

## 2. Redis keys

| Key | TTL | Content |
|---|---|---|
| `prices:latest:{commodity}:{mandi}` | 1h | latest reported price JSON |
| `forecasts:{commodity}:{mandi}` | 6h | forecast series JSON (≤30 days) |
| `futures:strip:{commodity}` | 12h | futures by expiry |

## 3. Price category mapping (from module spec)

| Category | Source of rows | Table |
|---|---|---|
| Historical Price | data.gov.in (past arrival_dates) | `mandi_prices` |
| Current Price | data.gov.in (latest arrival_date) | `mandi_prices` |
| Forecast Price | own models (statsmodels/LightGBM) or verified provider (ANGRAU AMIC) | `price_forecasts` |

Commodity futures (NCDEX) are a **fourth, separate view** — contract prices, not farmer mandi prices — stored in `futures_prices`.
