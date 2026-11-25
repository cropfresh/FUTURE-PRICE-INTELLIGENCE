# TICKET FPI-002 — Location-aware, crop-specific price & forecast experience

**Project:** CropFresh Agritech Pvt Ltd
**Module:** Market Intelligence
**STATUS:** APPROVED - implemented (Phases A–E complete; ticket closed)
**LAST UPDATED:** 2026-11-21
**STATUS EVIDENCE:** 2026-11-20 — Phase A verified: geo/cascade live, 6 contract tests, suite OK. Phase B verified 2026-11-20: **B1** — `horizon_days` column on `forecast_evaluations` (+ ALTER for existing DBs), `horizon_selection` table (best model + MAPE per bucket `1-3`/`4-7`/`8-14`), `scripts/backtest_horizons.py` walk-forward (14-day test window, 4 folds); backfill on 400 pairs scored 236 into `horizon_selection` (avg MAPE 4.3% / 5.7% / 6.3% by bucket — accuracy degrades with horizon, as expected). **B2** — `FPI_HORIZON_DAYS` env (default 7, cap 30) read by `engine.run_daily`; `evaluate_yesterday` records `horizon_days`; `scripts/retention.py` archives `price_forecasts` rows older than N days (default 60) into `price_forecasts_archive` (soft-delete; dry-run verified: 371,430 eligible rows, 0 moved). `price_forecasts.horizon_days` stores the generated horizon; on-demand 8–30-day responses slice stored/derived rows per the Phase A decision (cache + "not yet measured" label for 15–30). Tests: `tests/test_phase_b.py` 4/4; full suite 29/29 OK. 6 new contract tests in `services/forecast/tests/test_geo_cascade.py` against the real DB. Full suite: `cd services/forecast && DATABASE_URL="postgres://cropfresh:cropfresh-dev-only@localhost:5433/market_intel" /tmp/fpi-venv/bin/python -m pytest tests/ -q` → `29 passed, 16 warnings in 2.09s`. Live smoke: `/geo/cascade` → 25 states; `?state=Karnataka` → 18 districts; `?state=Karnataka&district=Kolar` → 17 mandis (first `Bangarpet` 13.14231/78.19151); unknown state → `{"detail": "NOT_FOUND: state 'Nowhere99' is not in mandi_geo"}`. Phase A decisions locked by user: 8–30-day horizons via on-demand generation with a few-hours cache (no 1.26M rows/day storage); 15–30-day forecasts shown with "not yet measured" label; transport rate editable in UI, default ₹1/km; retention by archive/soft-delete only, not in Phase A. Error-shape note: this codebase returns FastAPI default `{"detail": "NOT_FOUND: ..."}` for HTTPException (no `{"error":{}}` handler exists) — tests assert the real shape; contract doc reconciliation is an open item. **Phase C verified 2026-11-20:** `GET /api/v1/crop-view` in `services/forecast/app/main.py` (+ `app/crop_view.py`): origin via lat+lon or mandi name, else state/district ranking; evidence filter aligned with `recommend.py` (`MIN_REPORTING_DAYS = 2` with adaptive `least(...)` fallback — a rigid 5 dropped every real Tomato mandi, caught in smoke test); confidence labels only from `horizon_selection` bands (≤5% high / ≤8% medium / ≤12% low; >14d or no backtest → "not yet measured"); above-gate pairs move to `gated`; distance/net-price ranking via `recommend._haversine_km` in Python; 25-entry cap. Contract added as §1.9 in `04-API-CONTRACT.md`. Tests: `tests/test_crop_view.py` 13/13 (validation 422/404 paths, offline label bands, happy-path shape, origin mode). Full suite `42 passed, 17 warnings in 17.10s`. Live smoke: `?commodity=Tomato&days=7&state=Andhra Pradesh` → 10 nearby, rank 1 `Madanapalli APMC` ₹2600 (2026-11-19, stale: false, 7 forecast rows); origin mode lat 13.6/lon 78.5 r300 → 10 nearby, distance 94.0 km, net_price ₹2506. **Phase D verified 2026-11-20:** dashboard `/crop-view` page — `services/dashboard/app/crop-view/page.jsx` (server component fetches commodities via `apiGet`) + `components/CropViewClient.jsx` (client): state→district→mandi cascade reusing `/api/proxy?path=/api/v1/geo/cascade`, horizon picker 3/7/10/14/30, mandi table ranked by net price (origin mode) or modal price (state mode) with stale badges and ★ rank-1, per-mandi forecast table with 90% CI and confidence badge ("not yet measured" for >14d), gated-mandi notice, stale-data warning. Nav link added in `app/layout.jsx`. `npm run build` → route `/crop-view 2.52 kB` in manifest; 6 API-side contract tests `tests/test_crop_view_dashboard.py` pin cascade/crop-view shapes the page consumes. Full suite `48 passed, 17 warnings`. Browser check of the rendered page pending (dev-server start not approved in session). **Phase E verified 2026-11-21 (ticket closed):** Playwright E2E `services/dashboard/e2e-crop-view.mjs` (one-off script, not shipped) — 16/16 PASS at 390px and 1280px across two consecutive runs: cascade selects present with real state options, net-price ranking table, origin mode via `Rayachoti APMC` (note: `Madanapalli APMC` is **not** an Annamayya mandi in `/geo/cascade`; the earlier smoke-test note above reflects state-mode rank 1, and origin-mode e2e uses Rayachoti), per-mandi 7-day forecast table with 90% CI, no page errors; phone screenshot `services/dashboard/e2e-crop-view-390.png` reviewed — mobile layout clean, no overflow. Browser check of the rendered page: done. Error-shape reconciliation: done — `04-API-CONTRACT.md` errors row now documents the real FastAPI shapes (422 `{"detail":[{...}]}`, 404/503 `{"detail":"CODE: ..."}`), verified live (days=999 → 422; unknown commodity → 404 `NOT_FOUND`). Daily job re-verified via manual `run_daily.sh` run (cron missed 06:30 IST — machine off): 46 forecast rows for 2026-11-21, retention archived 371,430 rows (first real archival, `dry_run: False`).

**Depends on:** FPI-001 (implemented; see 05-TICKET-FPI-001.md).

---

## 1. Goal

A farmer or trader picks a crop (e.g. *Cluster beans*), shares location via browser GPS or a State → District → City/Mandi cascade, and picks a horizon (1–30 days, default 7). The app shows today's (or latest available) rate at **all nearby mandis where they can sell**, ranked by **net realisation after transport cost**, then a forecast for exactly the requested number of days.

## 2. Investigation findings (evidence, 2026-11-20)

All queries run against `market_intel` on localhost:5433.

### 2.1 Forecast horizon
- Engine: `HORIZON_DAYS = 7` (`engine.py:27`); `run_daily(horizon=…)` is parameterised but the daily job calls it with the default.
- Stored: `price_forecasts` holds exactly **horizon_days 1..7**, ~42,008–42,012 rows each. No row exists beyond day 7.
- API: `GET /api/v1/forecasts?days=…` is capped `le=30` (`main.py:120`) but returns only what is stored — asking for 8–30 days today returns fewer rows, silently.
- **Conclusion:** 8–30 day forecasts are *producible* (model code accepts any horizon; series exist) but are **not generated or stored today**. Generation cost: one `run_daily(horizon=N)` pass.

### 2.2 Real accuracy by horizon (honest answer: only 7d is measured)
- `forecast_evaluations` has **no `horizon_days` column**; 363 evaluations, all against day-7 forecasts. Overall MAPE **21.6%**.
- Backtested per-pair MAPE exists for 131 (commodity, mandi) pairs; **63 of 131 (48%) are gated** at `GATE_MAPE = 0.12` (`engine.py:27`).
- **Conclusion:** there is **no real per-horizon accuracy data for 1–6 or 8–30 days**. Any confidence label for those horizons must either (a) come from a new per-horizon backtest we run before launch, or (b) be labelled "not yet measured". We propose (a) for 1–14 and (b) for 15–30 — see §6.3.

### 2.3 "Beans" in the data (exact spellings, `mandi_prices`)
| commodity | mandis | latest arrival |
|---|---|---|
| Soyabean | 1,100 | 2026-04-20 |
| Black Gram (Urd Beans)(Whole) | 704 (+1 variant spelling: `Black Gram(Urd Beans)(Whole)` 10 mandis, 2026-11-19) | 2026-04-20 |
| **Cluster beans** | **518** | **2026-11-19 (fresh)** |
| Beans | 499 | 2026-04-20 |
| French Beans (Frasbean) | 299 | 2026-04-20 |
| Indian Beans (Seam) | 290 | 2026-04-20 |
| Guar Seed (Cluster Beans Seed) | 179 | 2026-04-20 |
| Bunch Beans | 14 | 2026-04-17 |
| Duster Beans | 13 | 2026-04-20 |
| Surat Beans (Papadi) | 12 | 2026-04-20 |

- `commodities` table lists only `Cluster beans` and `Black Gram(Urd Beans)(Whole)` of these — the picker is already commodity-table-driven.
- Varieties for `Beans`: `Beans (Whole)` (32,070 rows), `Other`, `Local`, `Hybrid`, `Sem /Semi`.
- **Key fact:** most "beans" spellings are **stale since 2026-04-20**; only `Cluster beans` (518 mandis) and `Black Gram(Urd Beans)(Whole)` (10 mandis, second spelling) have Nov-2026 data.

### 2.4 mandi_geo coverage
- 5,117 mandis, **all with lat/lon**, across 25 states, 469 districts. Cascade is buildable.
- Top states: Madhya Pradesh 639, Maharashtra 603, Kerala 575, Tamil Nadu 554, Uttar Pradesh 430, Gujarat 359, Rajasthan 285, Punjab 284.
- Name-matching gap: 6,367 distinct price-feed mandi names, 5,117 join to `mandi_geo` (case/trim-insensitive) — **~1,250 unmatched** (e.g. `Aamdi APMC`, `Abhanpur`). Nearby-mandi search by lat/lon works only for matched mandis; unmatched ones can still appear via state/district text.

### 2.5 Existing endpoints — how close are they?
- `GET /api/v1/best-price?commodity&lat&lon&transport_rate&limit&variety` (`main.py:197`): already accepts lat/lon, haversine distance, `transport_cost = dist × transport_rate`, `net_price`, and re-ranks by net (`recommend.py:315-347`). Confirmed working.
- `GET /api/v1/prices/current?commodity&state&mandi&limit` (`main.py:54`): flat list, latest-first; no distance, no per-mandi staleness flag beyond `last_seen`.
- **Missing for "all nearby mandis where I can sell":**
  1. No **radius_km** filter (best-price returns top-N by price *before* distance cut; far mandis can dominate).
  2. best-price ranks over a 30-day **median**, not "today's (latest) rate" — the ticket needs the latest per-mandi quote with its own date.
  3. No single response combining spot + forecast + gating reasons + confidence labels.
  4. No mandi-level `stale` definition (see §6.5).

### 2.6 Gating rule today
- Generation gate: `GATE_MAPE = 0.12` (`engine.py:273`) — pairs above it get **no forecast rows at all**.
- Display gate: `MAPE_SHOW_THRESHOLD = 0.08` (`recommend.py:29`) — stricter; forecasts with 8–12% MAPE are generated but hidden in best-price with a reason string.
- Beans pairs evaluated: 0 gated / 2 usable at 12% (tiny sample; most bean pairs have no evaluations).

### 2.7 Freshness (per-mandi)
- Latest arrival for `Cluster beans` overall: 2026-11-19 (yesterday) — but per-mandi it varies wildly (sample: Palamaner APMC 2026-11-19; many Tamil Nadu Uzhavar Sandhai mandis 2026-04-20; some 2023).
- **Proposed definition of stale (mandi-level):** `last_seen < as_of − 7 days` → `stale: true` on the mandi's rate card; `as_of − 30 days` → treat as "no current rate" and exclude from ranking but list under "no recent data". The commodity-level `stale` flag from `price_forecasts` (job failure) stays as is per AGENTS.md §6.2.

## 3. Design

### 3.1 Location input (dashboard)
- **GPS:** "Use my location" button → `navigator.geolocation.getCurrentPosition` with an explicit permission prompt copy explaining the position is used only for this request. **Coordinates are never stored** (no localStorage, no server persistence); sent only as query params over the proxy.
- **Fallback:** on denial/error/timeout (8 s), show a message and open the manual cascade.
- **Manual cascade:** State → District → City/Mandi, three `<select>`s populated from a new small endpoint `GET /api/v1/geo/cascade` (reads `mandi_geo`, cached in the dashboard route handler). Selecting a mandi sends its lat/lon as origin (from `mandi_geo`), so both paths converge on the same request shape.
- Default origin when nothing chosen: no ranking by distance — show state-wide best-price view with a hint.

### 3.2 API — `GET /api/v1/crop-view` (new)

Query params:
| param | type | notes |
|---|---|---|
| `commodity` | str, required | exact name from `commodities` |
| `lat`,`lon` | float | **either** lat+lon **or** `mandi` (origin mandi name); lat/lon wins |
| `state`,`district` | str, optional | filter mandi set when no origin given |
| `days` | int 1..30, default 7 | forecast horizon, validated server-side |
| `radius_km` | int, default 100, max 500 | only with origin |
| `transport_rate` | float ₹/km, default 1.0 | net realisation |

Response (`200`), error shape `{"error":{code,message}}` per 04-API-CONTRACT.md:

```json
{
  "commodity": "Cluster beans",
  "as_of": "2026-11-19",
  "days_requested": 7,
  "origin": {"lat": 13.2, "lon": 78.9, "mandi": "Palamaner APMC"},
  "radius_km": 100,
  "nearby": [
    {"mandi": "…", "state": "…", "district": "…", "distance_km": 12.4,
     "rate": {"modal_price": 4250, "min_price": 3800, "max_price": 4600,
              "arrival_date": "2026-11-19", "stale": false, "days_behind": 0},
     "net_price": 4237.6, "transport_cost": 12.4, "rank": 1,
     "forecast": {"rows": [{"date": "…", "price": 4300, "ci_low": 4100, "ci_high": 4500}],
                  "horizon_days": 7, "confidence": {"label": "medium", "mape_pct": 9.4, "basis": "backtest"},
                  "shown": true, "hidden_reason": null}}
  ],
  "no_data": [{"mandi": "…", "reason": "no price reported in last 30 days"}],
  "gated": [{"mandi": "…", "reason": "backtested MAPE 18.3% above 12% gate"}],
  "data_currency": {"latest_arrival": "2026-11-19", "stale": false, "generated_at": "…"}
}
```

Errors: `VALIDATION_ERROR` 422 (missing commodity; lat without lon; days out of 1..30; radius >500), `NOT_FOUND` 404 (unknown commodity), `UPSTREAM_UNAVAILABLE` 503.

### 3.3 Horizon behaviour (honest)
- **1–7 days:** works today with real stored data; forecast rows sliced to `days`.
- **8–14 days:** requires generating longer horizons. The model code accepts any horizon; we extend `run_daily` to run `horizon=30` and store all rows, then slice per request. **Cost:** larger `price_forecasts` (×~4.3). Honest caveat: accuracy beyond 7d is unmeasured.
- **15–30 days:** generated and returned, but every row carries `confidence.label = "not yet measured"` until per-horizon backtests exist. If the user (product) prefers, we may hide 15–30 behind a flag initially — decision requested in §8.
- The response always returns **exactly `days` rows or fewer with a `gated`/`no_data` reason** — never padded, never silently short.

### 3.4 Confidence labels (from real backtest data only)
| backtested MAPE (per pair, per horizon) | label |
|---|---|
| ≤ 5% | high |
| 5–8% | medium |
| 8–12% | low |
| > 12% | gated (no forecast shown) |
| no backtest | not yet measured |

Same numbers as the existing gates (`GATE_MAPE=0.12`, `MAPE_SHOW_THRESHOLD=0.08`); no invented constants. Per-horizon backtests are a build-phase task (§7, phase B2) — until they run, labels beyond 7d read "not yet measured".

### 3.5 UI (`services/dashboard/app/crop-view/page.jsx`, new `CropViewClient` component)
Reuses `CommoditySelect` and patterns from `BestPriceClient` (fetch via `/api/proxy`, loading/error/empty states, formatINR/formatDate).
- Crop selector (`CommoditySelect`).
- Location control: "Use my location" button + manual State → District → Mandi cascade; shows resolved origin ("near Palamaner APMC" / "12.4 km search").
- Horizon selector: 1–30 stepper/segmented control, default 7, with an inline note when >14 ("accuracy not yet measured beyond 14 days").
- Today's-rate cards: one per nearby mandi — modal ₹/q, arrival date, stale badge ("last reported 6 days ago"), distance, net price after transport, sorted best-first; ★ on rank 1.
- Forecast section: line chart (price + CI band) for exactly `days` days + compact table; per-horizon confidence chip.
- Best-place-to-sell panel: top 3 by net realisation, transport cost shown explicitly.
- States: loading skeleton, empty ("no mandis reported within 100 km"), stale banner (commodity-level, `generated_at` shown per AGENTS.md §6.2), gated notice, error box. Mobile-first, low-bandwidth (AGENTS.md §6.6): JSON capped by radius + `days`, no client-side polling.

### 3.6 Tests
- **API contract tests** (`services/forecast/tests/test_crop_view.py`): happy path; 422 for missing/invalid params (lat-without-lon, days=0/31, radius>500); 404 unknown commodity; error shape.
- **Horizon-limit tests:** days=1,7,30 → row counts; response never exceeds requested days; short series → fewer rows + reason.
- **Gated-pair tests:** pair with backtest MAPE >12% appears under `gated` with reason and no forecast rows; 8–12% pair → `low` label.
- **Location-fallback tests:** request with neither lat/lon nor mandi → state-wide mode; mandi-origin resolves lat/lon from `mandi_geo`.
- **Geolocation-permission tests (frontend):** mocked `navigator.geolocation` — grant, deny, timeout paths all render the manual cascade.
- **Linux Playwright check** (`e2e` script, Chromium): load `/crop-view`, pick crop, choose mandi via cascade, set horizon 7, assert rate cards + forecast table render; phone viewport 390 px.

## 4. Risks
1. **Accuracy collapse beyond 7d** — seasonal-naive/ensemble MAPE is already 21.6% at 7d on average; longer horizons will be worse. Mitigation: confidence labels + gate, never hide the number's basis.
2. **`price_forecasts` growth** — storing 30-day horizons for ~42k pairs/day ≈ 1.26M rows/day. Mitigation: run_daily with horizon=30 but consider retention policy (delete >35d-old rows) — decision in §8.
3. **1,250 unmatched geo names** — nearby search silently misses them. Mitigation: `no_data` list mentions unmatched mandis; alias table later.
4. **Data staleness** — most bean commodities end 2026-04-20; the demo crop must be `Cluster beans`. Mitigation: staleness flags everywhere (§2.7).
5. **GPS on http/low-end browsers** — geolocation needs secure context. Mitigation: manual cascade is the primary path on failure.

## 5. Open questions (for the user)
1. Generate-and-store 30-day horizons daily (bigger table) vs on-demand generation for 8–30 with caching?
2. Show 15–30 day forecasts labelled "not yet measured", or hide until per-horizon backtests land?
3. `transport_rate` default ₹1/km — keep, or surface a editable "your transport cost per km" input?
4. Retention: OK to delete `price_forecasts` rows older than ~35 days?

## 6. Phased build plan (small commits; each updates docs per Rule 15)
- **A. API read-path:** `geo/cascade` endpoint + tests. Commit A1.
- **B. Forecast horizon work:** B1 — per-horizon backtest script + `forecast_evaluations.horizon_days` column + backfill; B2 — extend `run_daily` to horizon 30 behind `FPI_HORIZON_DAYS` env; retention job. Commit B1, B2.
- **C. `/api/v1/crop-view`:** endpoint, contract tests, gated/horizon tests. Commit C1.
- **D. UI:** crop-view page, location control + cascade, rate cards, forecast chart/table, best-place panel, states; proxy route. Commit D1 (page skeleton), D2 (states + chart), D3 (geolocation).
- **E. E2E:** Linux Playwright check; docs (04-API-CONTRACT, 03-DATA-MODEL, PLAN.md) updated in same PRs.
