# FUTURE PRICE INTELLIGENCE — API CONTRACT

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0 (FastAPI, auto OpenAPI at `/docs`)
**Date:** 2026-11-19
**STATUS:** APPROVED (documents only — no code written yet)

---

All responses are JSON. Prices in ₹/quintal. Forecast horizons capped at 30 days. Reported prices always carry `arrival_date`; they are never presented as live.

## 1. Endpoints

### 1.1 Current prices
```
GET /api/v1/prices/current?commodity=onion&state=Karnataka&limit=50
```
Response 200:
```json
{
  "as_of": "2026-11-18",
  "results": [
    {
      "commodity": "onion", "mandi": "Hubli", "district": "Dharwad",
      "state": "Karnataka", "arrival_date": "2026-11-18",
      "min_price": 1250, "max_price": 2400, "modal_price": 1800
    }
  ]
}
```
`as_of` = the latest `arrival_date` present, so the UI can render "as reported on 2026-11-18".

### 1.2 Historical prices
```
GET /api/v1/prices/history?commodity=tomato&mandi=Kolar&from=2026-05-01&to=2026-11-18
```
Response 200: `{ "series": [ { "arrival_date", "min_price", "max_price", "modal_price" } ] }`
Returns 422 if range > 366 days (paged or downsampled rollups for longer).

### 1.3 Forecast prices
```
GET /api/v1/forecasts?commodity=onion&mandi=Hubli&days=14
```
Response 200:
```json
{
  "commodity": "onion", "mandi": "Hubli",
  "generated_at": "2026-11-19T06:40:00+05:30",
  "stale": false,
  "forecasts": [
    {
      "forecast_for_date": "2026-11-20", "horizon_days": 1,
      "forecast_price": 1820, "ci_low": 1690, "ci_high": 1950,
      "model": "lightgbm", "historical_accuracy": 0.91
    }
  ]
}
```
`stale: true` when the forecast job last failed — consumer must show the `generated_at` date.
Returns 404 when no forecast exists for the pair; **the API never fabricates a forecast**.

### 1.4 Futures strip (contract prices, not mandi forecasts)
```
GET /api/v1/futures?commodity=soybean
```
Response 200:
```json
{
  "commodity": "soybean", "exchange": "NCDEX", "trade_date": "2026-11-18",
  "contracts": [ { "contract_expiry": "2026-12-01", "price": 6200 },
                 { "contract_expiry": "2027-01-01", "price": 6350 } ]
}
```

### 1.5 Model accuracy
```
GET /api/v1/forecasts/accuracy?commodity=onion
```
Response 200: `{ "commodity": "onion", "mape_last_30d": 0.09, "per_mandi": [ { "mandi": "Hubli", "mape": 0.08 } ] }`

## 2. Conventions

| Topic | Rule |
|---|---|
| Versioning | Path prefix `/api/v1/` |
| Errors | `{"error": {"code", "message"}}`; codes: `VALIDATION_ERROR` 422, `NOT_FOUND` 404, `UPSTREAM_UNAVAILABLE` 503 |
| Auth | Module-internal for v1; token auth added when mounted behind the CropFresh platform backend |
| Cache | Redis in front of 1.1, 1.3, 1.4 (TTLs in data model doc) |
| Pagination | `limit`/`offset` on list endpoints, default 50, max 500 |
| Idempotency | Ingestion upserts keyed on natural keys (see data model unique indexes) — safe to re-run |

## 3. Admin endpoints (out of user-facing contract)

- `POST /admin/ingest/mandi` — trigger mandi-daily manually (retry path)
- `POST /admin/amic/bulletin` — upload AMIC PDF (multipart)
- `GET /admin/health` — service + last successful job timestamps
