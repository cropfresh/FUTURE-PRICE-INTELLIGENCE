# FUTURE PRICE INTELLIGENCE — ARCHITECTURE

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0
**Date:** 2026-11-19
**STATUS:** APPROVED (documents only — no code written yet)

---

## 1. Component diagram

```
                       ┌──────────────────────────────────────────────┐
                       │        Forecast Service (FastAPI, Python)     │
   External sources    │                                              │
   ───────────────     │  ┌──────────┐  ┌──────────┐  ┌────────────┐  │
data.gov.in ───────────┼─►│ Ingestion │─►│ Postgres │─►│ Forecast   │  │
  (daily mandi prices) │  │ jobs      │  │ + Time-  │  │ jobs       │  │
NCDEX bhavcopy ────────┼─►│ (Prefect/ │  │ scaleDB  │  │ (statsmods │  │
  (EOD futures)        │  │  cron)    │  └──────────┘  │  /LightGBM)│  │
ANGRAU AMIC PDFs ──────┼─►│           │                └─────┬──────┘  │
  (manual upload)      │  └──────────┘                      │         │
                       │        ┌──────────┐  ┌───────────▼───────┐ │
                       │        │  Redis   │  │ MLflow (metrics:  │ │
                       │        │  (cache) │  │ MAE/MAPE)         │ │
                       │        └──────────┘  └───────────────────┘ │
                       │         REST API: /prices/*  /forecasts/*  │
                       └──────────────────────┬─────────────────────┘
                                              │
                            ┌─────────────────┴─────────────────┐
                            │   Dashboard (Next.js + Recharts)   │
                            │  forecast vs actual, futures strip │
                            └───────────────────────────────────┘
```

## 2. Components

### 2.1 Ingestion jobs
- **mandi-daily**: fetch data.gov.in resource `9ef84268-...` once per day → upsert into TimescaleDB hypertable; dedup on `(commodity, mandi, arrival_date)`; each row keeps `arrival_date` so the UI can label data as "as reported on <date>". Verified live 2026-11-19; API ignores `limit` (~10 rec/page), read-timeouts Python's default UA (curl-style UA required), 429 backoff built in.
- **ncdex-eod**: **verified working route (2026-11-19)** — `GET https://www.ncdex.com/markets/bhavcopy?file_type_both=final&type_both=bhavcopy&bhavcopy_for=both&filedate_both=<YYYY-MM-DD>&format_both=csv_file` returns a zip with `FO_<DDMMYY>_FINAL.csv` (FUTCOM rows: symbol, expiry MM/DD/YYYY, closing price in RS/QUINTAL). Download EOD → parse FUTCOM rows → upsert into `futures_prices`.
- **amic-manual**: operator uploads AMIC PDF bulletins to object storage; a parser (or manual keying for v1) stores forecast rows tagged `source=ANGRAU-AMIC`.

### 2.2 Forecast jobs
- Per `(commodity, mandi)` series: select model — SARIMA/ETS baseline first, LightGBM with lags/calendar/weather features when history is sufficient.
- Output stored as `CommodityPriceForecast` rows with confidence interval and `historical_accuracy` (measured MAPE from MLflow, benchmarked against AMIC's 86.54–96.38%).
- **Daily evaluation**: yesterday's forecast vs actual actual price written back as metrics — closes the accuracy loop.

### 2.3 API (FastAPI)
Single service exposing the module (see `04-API-CONTRACT.md`). When the main CropFresh platform backend is identified, this service can move behind it as an internal forecast service.

### 2.4 Dashboard (Next.js)
Reads only from the API. Pages: price history + current prices, forecast with confidence bands, futures strip, data-freshness labels. Mobile-first for farmer-facing views.

## 3. Data flow (forecast lifecycle)

1. 06:00 IST — `mandi-daily` ingests yesterday's reported prices.
2. 06:30 IST — `forecast-daily` regenerates forecasts up to +30 days; stores with CI + accuracy.
3. 06:40 IST — evaluation job records MAE/MAPE per model/commodity in MLflow; latest accuracy is surfaced via API.
4. EOD — `ncdex-eod` updates futures strip.
5. On demand — dashboard reads current + forecast data; cache TTL: current prices 1h, forecasts 6h.

## 4. Non-functional

| Concern | Approach |
|---|---|
| Data freshness | Never present reported prices as live; always show `arrival_date` |
| Low bandwidth | Forecast responses capped at 30-day horizon; no client-side model |
| Failure mode | If ingestion or forecast job fails, API serves last known forecast flagged `stale: true` with its date — never silently hides data |
| Secrets | data.gov.in API key via environment variable / Vault, never in code |
| Scale | Single service, single Postgres; split only when platform backend needs it |
