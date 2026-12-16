# API and dashboard contract — multi-horizon forecasts

**STATUS:** APPROVED (documents only) — target contract for Phase E; the current shapes below were read from the code on 2026-12-14.
**LAST UPDATED:** 2026-12-15
**STATUS EVIDENCE:** 2026-12-15 (story 1.4) — `GET /api/v1/accuracy/summary` now carries `data_as_of` + `stale` (freshness from the canonical store, REQ-11) and `/admin/health` serves `reconciliation` from `market_intel.reconciliation_log` (REQ-08); verified by `tests/test_market_api.py` (16 passed); the doc remains a target contract for Phase E.
**STATUS EVIDENCE:** 2026-12-14 — shapes read from `services/forecast/app/main.py`: `/api/v1/forecasts` (line 177, `days` capped `le=30`, returns `{commodity, mandi, generated_at, stale, disclaimer, forecasts[]}`), `/api/v1/commodities` (line 499, reads `market_intel.commodity_mandi_data_quality`), `/healthz` (515), `/readyz` (521), `/admin/health` (537). API was not running during measurement, so no latency figure was taken.

Companion to `initiative-fpi-multihorizon.md` (REQ-32…REQ-40).

## 1. Conventions

- Base path `/api/v1`; breaking changes ship as `/api/v2` rather than a silent shape change.
- Error envelope for every 4xx/5xx: `{"error": {"code": "...", "message": "...", "details": {...}}}`. Today the service returns FastAPI's `{"detail": "..."}`; Phase E moves callers to the envelope and keeps `detail` absent rather than duplicated.
- Codes in use: `INVALID_HORIZON`, `UNSUPPORTED_HORIZON_FOR_CROP`, `INSUFFICIENT_HISTORY`, `NOT_FOUND`, `UNAUTHORIZED`, `DB_UNAVAILABLE`.
- Status codes: 200 read, 404 unknown entity, 422 invalid parameter, 503 dependency down. A refused horizon is **200 with `status: unsupported_horizon_for_crop`**, not an error — the request was valid, the advisory is not offered.
- `/admin/*` mutating endpoints require `X-Admin-Token` matching `ADMIN_API_TOKEN`; unset token fails closed with 503 (AGENTS.md §6.5). `/admin/health` stays public and aggregate-only.
- Ingestion triggers are idempotent by business key `(state, district, market, arrival_date, commodity, variety, grade)`: a repeat call re-reads the same upstream page and inserts nothing new.

## 2. Endpoint set

| Endpoint | Change | Purpose |
| --- | --- | --- |
| `GET /healthz` | keep | Liveness, no database call |
| `GET /readyz` | keep | Readiness, one `SELECT 1` |
| `GET /admin/health` | extend | Ingestion freshness, gap counts, model and exogenous freshness, evaluation status |
| `GET /api/v1/forecasts` | replace | Multi-horizon advisory with support status, P10–P90, champion |
| `GET /api/v1/commodities` | extend | Storability class, maximum supported horizon, canonical as-of |
| `GET /api/v1/accuracy/summary` | extend | Breakdown by horizon, model family, crop class, with baseline lift |
| `GET /api/v1/context/seasonal` | new | Crop season, sowing/harvest window, festival flags for an entity |
| `GET /api/v1/context/weather` | new | Rainfall and temperature series plus anomaly for an entity |
| `GET /api/v1/prices/current`, `/history`, `/geo/cascade`, `/futures` | keep | Existing read paths |

## 3. `GET /api/v1/forecasts`

Query: `commodity` (required), `mandi` (required), `state` (optional, disambiguates same-named mandis), `horizon_days` (one of 7, 14, 30, 60, 90, 120, 180; default 7).

`days` is retired as a free integer. Any other value returns 422 `INVALID_HORIZON` listing the supported set, never a clamped horizon.

```json
{
  "commodity": "wheat",
  "mandi": "Indore",
  "state": "Madhya Pradesh",
  "status": "supported",
  "horizon_days": 90,
  "point_forecast": 2475.0,
  "interval": {"p10": 2280.0, "p90": 2705.0},
  "champion_model": "lightgbm",
  "data_as_of": "2026-12-13",
  "generated_at": "2026-12-14T22:05:11",
  "exogenous_coverage": {
    "msp": true, "weather": false, "futures": false,
    "coverage_note": "weather and futures absent for this entity"
  },
  "currency": "INR_per_quintal",
  "advisory_disclaimer": "Advisory estimate from historical mandi prices. Not a guarantee; do not use as the sole basis for a sale or storage decision."
}
```

`status` enum: `supported` | `unsupported_horizon_for_crop` | `insufficient_history`. A refused response keeps the same envelope, sets `point_forecast` and `interval` to `null`, and adds `reason` plus `max_supported_horizon_days`:

```json
{
  "commodity": "tomato", "mandi": "Kolar", "status": "unsupported_horizon_for_crop",
  "horizon_days": 90, "point_forecast": null, "interval": null,
  "max_supported_horizon_days": 30, "crop_class": "perishable",
  "reason": "perishable class is served to 30 days; measured 90-day error exceeds the advisory floor",
  "data_as_of": "2026-12-13",
  "advisory_disclaimer": "Advisory estimate from historical mandi prices. Not a guarantee; do not use as the sole basis for a sale or storage decision."
}
```

`champion_model` enum: `lightgbm` | `xgboost` | `catboost` | `ensemble` | `ridge` | `seasonal_naive` | `naive` | `holt_winters` | `moving_avg`. The last two are retained for stored forecasts the selector has not re-scored; new forecasts carry one of the first seven.

`stale` remains supported for backward compatibility and is `true` whenever `data_as_of` is older than the run date (INV-5). The row-level `forecasts[]` array is retired from this endpoint; a range of horizons is requested one horizon at a time, and the dashboard issues the calls.

## 4. `GET /api/v1/accuracy/summary`

Query: `window_days` (default 30, max 365), `horizon`, `model_family`, `crop_class`, `commodity` — all optional filters.

```json
{
  "window_days": 30,
  "generated_at": "2026-12-14T22:10:00",
  "last_successful_ingestion": "2026-12-14",
  "data_as_of": "2026-12-14",
  "stale": false,
  "evaluated_forecasts": 559,
  "breakdown": [
    {"horizon_days": 7, "model_family": "seasonal_naive", "crop_class": "cereal",
     "n": 356, "mape_median": 19.46, "mape_mean": 22.10, "mae": 141.2,
     "bias_pct": -7.0, "directional_accuracy": 0.485,
     "naive_mape_median": 21.80, "baseline_lift": 0.107}
  ],
  "note": "mape_median and mape_mean are separate by design (D5)"
}
```

Rules: `n` is reported per row so a thin bucket is visible; a bucket with `n < 30` is marked `"low_sample": true`. `last_successful_ingestion` comes from the canonical store's latest `arrival_date`, not from a job log (REQ-11); `data_as_of` carries that date and `stale` is true when it is older than the 2-day freshness budget (INV-5). `evaluated_forecasts` counts rows inside the window that carry a computed `pct_error`.

## 5. `GET /api/v1/commodities`

```json
{
  "commodities": [
    {"commodity": "wheat", "markets": 412, "as_of": "2026-12-14",
     "crop_class": "cereal", "storable": true, "max_horizon_days": 180,
     "exogenous": {"msp": true, "weather": false, "futures": false}}
  ]
}
```

The `as_of` value must be the maximum `arrival_date` for that commodity in `market_intel.mandi_prices`, or the row is marked stale with the mart's date in `mart_as_of` (REQ-10, REQ-37). Today the endpoint reads `commodity_mandi_data_quality`, whose sum is 14,597 rows behind the store.

## 6. Context endpoints (new)

`GET /api/v1/context/seasonal?commodity=&state=&as_of=` → `{crop_season, sowing_window, harvest_window, festival_flags[], seasonal_index_by_month[], source_date}`.

`GET /api/v1/context/weather?state=&from=&to=` → `{series: [{obs_date, rainfall_mm, tmin_c, tmax_c}], cumulative_anomaly, coverage_pct, source: "nasa_power", stale}`.

Both return `source_date` no later than the requested `as_of`; a series that cannot honour that returns 422 `INSUFFICIENT_HISTORY` rather than a silently truncated window (INV-2).

## 7. Health endpoints and latency budget

| Endpoint | Work | Budget | Basis |
| --- | --- | --- | --- |
| `GET /healthz` | none | ≤ 100 ms | process check |
| `GET /readyz` | one `SELECT 1` | ≤ 300 ms | one round trip |
| `GET /admin/health` | aggregates plus freshness | ≤ 2 000 ms | docstring at `main.py:525` records "tens of seconds" today; FPI-003 targeted sub-2 s |
| `GET /api/v1/forecasts` | one indexed lookup | ≤ 500 ms | single row set |
| `GET /api/v1/commodities` | one grouped scan of the mart | ≤ 1 000 ms | mart indexed by commodity |
| `GET /api/v1/accuracy/summary` | aggregate over evaluations | ≤ 1 000 ms | index on `evaluated_at` |

Budgets are an Assumption for Phase E and become pass conditions in Phase F (OKR-5). `/admin/health` reports `ingestion: {latest_arrival_date, age_hours, stale}`, `gaps: {calendar_gaps_rows, known_upstream_gaps, unclassified}`, `models: {last_generated_at, champions_by_horizon}`, `exogenous: {msp, weather, futures}`, `evaluation: {evaluated_forecasts, last_evaluated_at}` and `reconciliation` (the latest stored `reconcile.report()` row: canonical count, per-store count, difference, `reconciled`) — and it must not call `count(*)` on the 28M-row store per request.

## 8. Dashboard contract (`services/dashboard`)

- Horizon chips: `7d`, `30d`, `3m`, `6m` map to 7, 30, 90, 180; a champion can be missing at one chip and present at another.
- Chart: P50 line with a P10–P90 band; the band is drawn only when both quantiles are present.
- Refusal: an `unsupported_horizon_for_crop` response renders the reason and the maximum supported horizon, with the alternative chip offered — never an empty chart and never a forecast from a shorter horizon stretched to fill it.
- Accuracy cards: per selected horizon, `mape_median`, `n`, `directional_accuracy` and `baseline_lift`, with `low_sample` shown when `n < 30`.
- Staleness: `data_as_of` is displayed next to the chart; `stale: true` adds the flag, it never hides the number (INV-5).

## 9. Test obligations (Phase E, verified in Phase F)

| Test | Asserts |
| --- | --- |
| forecast happy path | 200 and every documented field present for each of the seven horizons |
| invalid horizon | 422 `INVALID_HORIZON` with the supported set in `details` |
| perishable refusal | 200 with `unsupported_horizon_for_crop` and `max_supported_horizon_days: 30` |
| insufficient history | 200 with `insufficient_history` for a series below the minimum observations |
| accuracy breakdown | totals per bucket equal the unfiltered total; `n` sums to `evaluated_forecasts` |
| canonical read path | no query text in the app references `public.mandi_prices` |
| health budget | each endpoint answers 200 inside its budget against the dev database |
