# TICKET FPI-004 — Location-aware /forecast page + /market endpoints

**Project:** CropFresh Agritech Pvt Ltd — Market Intelligence (FPI)
**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-26
**STATUS EVIDENCE:** 2026-11-26 — full backend suite `Ran 64 tests ... OK` (54 prior + 10 new, `services/forecast/.venv/bin/python -m unittest discover -s tests -t .`); Next.js `npm run build` emitted all routes incl. `ƒ /forecast 4.76 kB`; `node e2e-market-forecast.mjs` → `13/13 checks passed` on real db data (dev server :3200, API :8000).

## 1. Goal

On `/forecast`, a farmer picks a crop, their location (manual cascade or browser
geolocation) and a travel radius (25/50/75/100 km), then sees the latest actual
mandi rate around them, a nearby-mandi list (distance, latest price, price date,
7-day change, freshness), and a 7/14/30-day forecast with a confidence range.
Mandis with no data are listed without prices; forecasts state their scope;
nothing is fabricated.

## 2. Implementation

- `services/forecast/app/market.py` — `rates_nearby()` and `forecast_nearby()`.
  Bounding-box prefilter on `mandi_geo` + exact haversine (`recommend._haversine_km`);
  latest-rate per mandi from `mandi_prices` inside a 30-day window via
  `DISTINCT ON` on the `uq_mandi_prices` index (no full-table scan);
  7-day change vs the previous market day in [latest-10, latest-4].
- `services/forecast/app/main.py` — `GET /api/v1/market/rates-nearby`,
  `GET /api/v1/market/forecast` (404 unknown commodity; 422 out-of-range).
- `services/dashboard/app/forecast/page.jsx` +
  `services/dashboard/components/MarketForecastClient.jsx` — searchable
  commodity, State→District→Mandi cascade (`/geo/cascade`), "Use my location",
  radius + horizon chips, best-price hero (always stamped with its date),
  mandi list, SVG chart with confidence band, EN + Kannada labels.
- Forecast reuse: `crop_view._forecast_block` + `confidence_label`; scope
  `mandi-specific` / `nearby-market-blended` / `district-level` / `no_data`;
  gated pairs (>12% holdout MAPE) are never shown or blended.

## 3. Honest-data guarantees

- No recent data → `price: null` rows + `no_data: true` + warning; never a
  made-up rate (e2e Flow A asserts no ₹ appears for Ragi near Kolar).
- Forecast only from stored gate-passing rows; `no_data` otherwise, with
  per-cause warnings (gated count, no-stored-forecast count).
- Prices always shown with `arrival_date`; never labelled live.

## 4. Tests

- API: `tests/test_market_api.py` (10 tests; contract shapes, radius filtering,
  404, no-nearby, no-recent-data, horizon validation, scope, no-fabrication).
- E2E: `services/dashboard/e2e-market-forecast.mjs` (Playwright, 13 checks —
  Flow A Ragi/Kolar no-data, Flow B Maize/Balaghat blended chart).
