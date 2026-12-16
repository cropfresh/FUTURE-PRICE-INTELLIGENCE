# FUTURE PRICE INTELLIGENCE — API CONTRACT

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**Version:** 1.0 (FastAPI, auto OpenAPI at `/docs`)
**Date:** 2026-11-20
**STATUS:** APPROVED - implemented (FPI-002 Phases A–C; see 06-TICKET-FPI-002.md; FPI-003 health/alerts + configurable CORS below)
**LAST UPDATED:** 2026-12-15
**STATUS EVIDENCE:** 2026-12-15 (story 1.4) — `GET /admin/health` now also serves `reconciliation` (the latest `market_intel.reconciliation_log` row: canonical count, per-store count/difference/`reconciled`), read from the ledger instead of a per-request `count(*)` on the 31.8M-row store (REQ-08); farmer-facing connections open via `connect(canonical_only=True)` and a read that would resolve to the legacy `public.mandi_prices` fails with 503 `LEGACY_READ_REFUSED` (REQ-10) — covered by `tests/test_market_api.py` (16 passed). Details in the payload section below.
**STATUS EVIDENCE:** 2026-11-26 — crop-view §1.9: `data_currency` is selection-scoped (`latest_arrival`/`stale`/`days_behind` judged on the state/district/radius in view, plus `commodity_latest_arrival` global max) and empty views carry a truthful `notice` (feed-gap date) instead of a bare "No reportable mandis" — Tomato/Karnataka regression pinned in `tests/test_crop_view.py::TestCropViewHappyPath::test_stale_scope_and_empty_notice` (16/16 OK).
**STATUS EVIDENCE:** 2026-11-25 — `/admin/health` now returns `db.coverage` (days_behind, max_gap_days, duplicate_mandi_names) and `db.recent_alerts` (last 5 `job_alerts` rows) — `services/forecast/app/main.py` + `app/health.py`, covered by `tests/test_phase_b.py::TestDataHealth` (OK). CORS origins come from `CORS_ORIGINS` (comma-separated; default `localhost:3100`/`127.0.0.1:3100`) — `services/forecast/app/config.py`.
**STATUS EVIDENCE:** 2026-11-21 — error shapes verified against the live API (`docker compose` stack on :8000): 422 returns `{"detail":[{...}]}` for days>30; unknown commodity returns 404 `{"detail":"NOT_FOUND: no mandi prices for commodity 'Nope'"}`. E2E: 16/16 checks pass in `services/dashboard/e2e-crop-view.mjs` (390px and 1280px). Admin token auth evidence (2026-11-20): 6/6 tests pass in `services/forecast/tests/test_admin_auth.py` (`unittest -v`, exit 0); all mutating `/admin/*` endpoints require `X-Admin-Token` matching `ADMIN_API_TOKEN`; missing/invalid → 401; unset token env → 503 (fail closed); `/admin/health` stays public.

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

### 1.6 Best-price recommendation
```
GET /api/v1/best-price?commodity=onion&lat=15.36&lon=75.12&transport_rate=12&variety=local&limit=10
```
Ranks mandis for a commodity. Without `lat`/`lon` it ranks by modal price; with them
(the customer's village), ranking switches to **net realisation**: price minus estimated
transport at `transport_rate` ₹/quintal/km.

Query params: `commodity` (required), `limit` (default 10, max 50), `lat` (−90..90),
`lon` (−180..180), `transport_rate` (default 1.0, 0..100), `variety` (optional).

Response 200: ranked list with `mandi`, `rank_price`, `net_realisation` (when origin given),
`as_of` (latest arrival date used). 404 when no mandi prices exist for the commodity.

### 1.7 Recommendation hit-rate
```
GET /api/v1/recommendations/hit-rate?commodity=onion&days=30
```
Scores logged recommendations: did the mandi we ranked #1 on `as_of` stay in the top 3 on
`as_of + 1`? `days` window (default 30, max 180).

Response 200: `{ "commodity", "window_days", "days_scored", "hit_rate_top3", "detail": [ { "as_of", "ranked_mandi", "rank_next_day" } ], "note" }`.
`hit_rate_top3` is `null` until recommendations are logged on consecutive days.

### 1.8 Commodities covered
```
GET /api/v1/commodities
```
Response 200: `{ "commodities": [ { "commodity", "markets", "as_of" } ] }` — every commodity
in `mandi_prices`, its distinct mandi count, and its latest `arrival_date`.

### 1.9 Crop view (FPI-002 phase C)
```
GET /api/v1/crop-view?commodity=Tomato&days=7&lat=13.6&lon=78.5&radius_km=300&transport_rate=1
GET /api/v1/crop-view?commodity=Tomato&days=7&mandi=Madanapalli%20APMC
GET /api/v1/crop-view?commodity=Tomato&days=7&state=Andhra%20Pradesh
```
Location-aware price + forecast view. Origin is `lat`+`lon` (wins) or a `mandi` name
(geo-resolved); with neither, `state`/`district` filtering is required (422 otherwise).
`days` slices the stored forecast horizon (1–30). `radius_km` 1–500 (default 100).

Response 200: `{ "commodity", "as_of", "days_requested", "origin", "radius_km", "nearby": [
  { "rank", "mandi", "state", "district", "rate": { "modal_price", "min_price", "max_price",
  "arrival_date", "stale", "days_behind" }, "forecast": { "rows": [ { "date", "price",
  "ci_low", "ci_high" } ], "horizon_days", "confidence": { "label", "mape_pct", "basis" },
  "shown", "hidden_reason" }, "distance_km", "transport_cost", "net_price" } ],
  "no_data", "gated", "data_currency": { "latest_arrival", "stale", "days_behind",
  "commodity_latest_arrival", "generated_at" }, "notice"? }.
`distance_km`/`transport_cost`/`net_price` present only in origin mode (ranked on net
realisation; otherwise ranked on median modal price, max 25 entries). `confidence.label`
comes only from real backtests (`horizon_selection`; bands high ≤5% / medium ≤8% / low ≤12%;
no backtest or days > 14 → "not yet measured"; above the 12% gate → mandi moved to `gated`).
Rates always carry `arrival_date` + `stale` — never shown as live (rule 2).
`data_currency.latest_arrival`/`stale`/`days_behind` are judged on the **selection's own
scope** (state/district or radius), not the commodity's freshest market anywhere;
`commodity_latest_arrival` reports that global max for comparison. When `nearby` is empty
the response carries `notice` — a plain-language reason naming the date the source feed
last reported this commodity in scope (reporting gap) or that it never did — never a bare
"No reportable mandis" (2026-11-26: Tomato/Karnataka case, feed gap since 2026-04-18).

Errors: `VALIDATION_ERROR` 422 (missing commodity; lat without lon; days out of 1..30;
radius >500; no origin and no state/district), `NOT_FOUND` 404 (unknown commodity).

## 2. Conventions

| Topic | Rule |
|---|---|
| Versioning | Path prefix `/api/v1/` |
| Errors | FastAPI native shape: validation failures are 422 `{"detail": [{...}]}`; handler-raised errors are `{"detail": "CODE: message"}` with codes `NOT_FOUND` 404 (unknown commodity / no mandi in radius / no origin and no state-district), `UPSTREAM_UNAVAILABLE` 503. (The earlier `{"error": {"code", "message"}}` envelope is not implemented — the code uses FastAPI `HTTPException`, so `detail` carries the error.) |
| Auth | Public `/api/v1/*` reads are module-internal for v1; mutating `/admin/*` endpoints require the `X-Admin-Token` header (see §3) |
| Cache | Redis in front of 1.1, 1.3, 1.4 (TTLs in data model doc) |
| Pagination | `limit`/`offset` on list endpoints, default 50, max 500 |
| Idempotency | Ingestion upserts keyed on natural keys (see data model unique indexes) — safe to re-run |

## 3. Admin endpoints

All mutating `/admin/*` endpoints require **admin token authentication**:

- Send the token as the header `X-Admin-Token: <value>`.
- The server compares it against the `ADMIN_API_TOKEN` environment variable
  (constant-time comparison; the token is never logged or echoed in errors).
- **Missing or invalid token → `401`** with body
  `{"detail": "UNAUTHORIZED: missing or invalid admin token"}` and a
  `WWW-Authenticate: X-Admin-Token` header.
- **`ADMIN_API_TOKEN` unset or empty on the server → `503`** with
  `ADMIN_UNCONFIGURED` — the endpoints fail closed, never open.
- `GET /admin/health` remains public: it returns only aggregate counts,
  latest dates, coverage quality (`days_behind`, `max_gap_days`,
  `duplicate_mandi_names` — FPI-003), the latest store-reconciliation report
  (`reconciliation`: canonical count, per-store count/difference/`reconciled`,
  read from `market_intel.reconciliation_log` — never a per-request
  `count(*)` — REQ-08) and the last 5 `job_alerts` rows; no secrets, no token
  material. `continuity` and `reconciliation` both carry `ok`: `true` on a
  successful read, `{"ok": false, "error": ...}` when that read failed
  (`reconciliation` is `null` before the first recorded run).

Endpoints:

- `POST /admin/ingest/mandi` — trigger mandi-daily manually (retry path); optional `max_pages` — **auth required**
- `POST /admin/ingest/ncdex?days=1` — backfill NCDEX bhavcopy for the last `days` days (default 1); returns `{ "days", "rows_stored" }` — **auth required**
- `POST /admin/forecast/run` — trigger the daily forecast run (`engine.run_daily`) — **auth required**
- `POST /admin/amic/bulletin?published_period=&crops_covered=` — upload AMIC PDF (multipart; `crops_covered` comma-separated). Stores the file (local disk via `AMIC_STORAGE_DIR`, MinIO/S3 swap-in later keeps the same `s3_key`) and the metadata row in `amic_bulletins`. Returns `{ "bulletin_id", "s3_key", "published_period", "crops_covered", "uploaded_at" }`. — **auth required**
- `POST /admin/amic/forecast` — manual keying of verified AMIC seasonal forecasts (PDF auto-parsing deferred): body `{ bulletin_id, commodity, mandi, forecasts: [{ forecast_for_date, horizon_days, forecast_price, ci_low?, ci_high?, historical_accuracy? }] }`. The commodity must be in the bulletin's `crops_covered` (else 422); rows land in `price_forecasts` with `model='angrau-amic'` and the bulletin's `published_period` as `model_version`; re-keying the same bulletin/pair/date is idempotent (rows counted in `rows_skipped_duplicate`). — **auth required**
- `GET /admin/health` — service health, coverage quality, store reconciliation (REQ-08) + recent `job_alerts` (FPI-003) — **public**
- Browser origins: CORS is configurable via `CORS_ORIGINS` (comma-separated; default `http://localhost:3100,http://127.0.0.1:3100`) — FPI-003.

## GET /api/v1/market/rates-nearby (FPI-004, 2026-11-26)

Query: `commodity` (required), `lat`, `lon` (required), `radius_km` (1–500, default 100), `max_results` (1–100, default 25).
200 body: `{commodity, as_of, origin, radius_km, generated_at, mandis[], mandis_total, with_data_count, best, warnings[], no_data}`. Each mandi: `{mandi, district, state, lat, lon, distance_km, price|null, price_change_7d_pct, data_freshness(fresh≤2d|recent≤7d|stale|no_data), has_recent_data}`; `price` = `{arrival_date, min_price, max_price, modal_price}` or null when no data in the 30-day window — rates are never invented. Errors: 404 `NOT_FOUND` for an unknown commodity; 422 validation.
Status evidence: live curl + TestClient 2026-11-26 (Tomato/Kolar: 59 mandis, 4 with data; Ragi/Kolar: `no_data: true`).

## GET /api/v1/market/forecast (FPI-004, 2026-11-26)

Query: `commodity`, `lat`, `lon` (required), `radius_km` (default 100), `days` (1–30, default 7).
200 body: `{commodity, as_of, origin, radius_km, days, scope, forecast, source_mandis[], gated[], warnings[], generated_at}`. `scope` states exactly what the forecast is: `mandi-specific`, `nearby-market-blended` (mean of stored mandi forecasts in radius; sources listed), `district-level` (fallback, clearly labelled), or `no_data`. Only stored, gate-passing (holdout MAPE ≤ 12%) forecasts are served or blended; confidence comes from real backtests. Errors: 404 unknown commodity; 422 `days` outside 1–30.
Status evidence: live TestClient 2026-11-26 (Maize/Balaghat: `nearby-market-blended`, 7 rows, sources Palari APMC + Seoni APMC; Tomato/Kolar: `no_data` with per-cause warnings).
