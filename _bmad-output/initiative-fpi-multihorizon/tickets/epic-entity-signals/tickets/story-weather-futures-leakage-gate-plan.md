---
title: 'Weather and futures join by origin date and a leak fails the build'
type: feature
ticket: '3'
created: '2026-12-16'
status: built
baseline_revision: '7d2904d'
route: full
route_source: auto
---

# Weather and futures join by origin date and a leak fails the build — implementation plan

## Intent

**Traces:** REQ-17, REQ-18, REQ-19, INV-2

**Problem:** `features.weather_daily` is empty (0 rows, checked 2026-12-16 on `127.0.0.1:5433/market_intel`) and the nine weather features declared in `services/forecast/features/spec.py::_weather()` (lines 316-345: `rain_7d_mm`, `rain_30d_mm`, `tmax_c`, `tmin_c`, `rh_mean_pct`, `rain_growing_mm`, `rain_harvest_mm`, `extreme_rain_flag`, `extreme_heat_flag`) are dormant NULLs. `features.futures_daily` holds 112 NCDEX rows on one trade date (2026-12-04) and is not joined to `features.price_features` at all. Nothing in the build fails when a feature carries a source date after the origin (REQ-19): the leakage contract is today enforced only inside each SQL clause and proven by the test-side cut `test_16_leakage_perturb_future`, not by the build itself.

**Approach:**
1. **Weather load (gated bulk write).** Run `lab/ingest_weather.py` against NASA POWER (public, keyless reanalysis, PRD §8 D4: state-level is the weather source of record for Phase B) for 2020-01-01 → yesterday, writing `features.weather_daily` rows with `region_type='state'`, `region_name` = `market_intel.geo_entity.state_name`, `source` naming NASA POWER. Dry-run first (`--dry-run`), then ask the user in writing before the real upsert (standing write policy). Needs network access to `power.larc.nasa.gov` (request via the network tool). OQ-4 carried open: the feature join takes a district row when one exists, else the state row — so a future district-grain load re-slices the same features without renaming or re-graining anything.
2. **Weather features (REQ-17).** Populate the dormant weather columns from `features.weather_daily` at obs dates `<= T-1`: `rain_7d_mm` / `rain_30d_mm` (trailing sums [T-7, T-1] and [T-30, T-1]); `tmax_c` / `tmin_c` (latest value at obs_date `<= T-1`); `rain_cum_year_mm` / `rain_cum_monsoon_mm` from `features.v_weather_seasonal` at the latest obs_date `<= T-1`; and the cumulative seasonal anomalies `rain_cum_anomaly_pct` = (season-to-date cumulative rainfall / mean of the same month-day cumulative over strictly prior years − 1) × 100, `temp_cum_anomaly_c` = (mean `temp_max_c` season-to-date − mean over the same window in strictly prior years), both computed only from obs dates `<= T-1`. `rh_mean_pct` stays NULL (NASA POWER request carries no humidity parameter — missing, never fabricated); `rain_growing_mm`, `rain_harvest_mm`, `extreme_rain_flag`, `extreme_heat_flag` stay dormant NULLs this story (no agreed thresholds; REQ-17 does not name them).
3. **Futures features (REQ-18).** New `futures` feature group joined through a small explicit code map (`features.futures_commodity_map`, `marketsymbol -> commodity_name`) seeded with only unambiguous NCDEX codes (e.g. `COTTON` → `Cotton`, `CASTOR` → `Castor Seed`, `BAJRA` → `Bajra (Pearl Millet/Cumbu)`); unmapped codes stay unmapped. Columns (rows with `trade_date <= T-1` only): `futures_present` (boolean missingness indicator — true iff the row's commodity has a mapped futures series with a trade_date `<= T-1`), `futures_last_price` (latest trade date's nearest-expiry price), `futures_days_to_expiry`, `futures_basis_pct` = (futures_last_price / last_known_price − 1) × 100 when both exist, `futures_curve_slope_pct` = (far − near) / near × 100 for that trade date when ≥ 2 contracts exist. No substitute commodity's curve is ever read.
4. **Leakage gate (REQ-19).** New `services/forecast/features/gate.py::run_leakage_gate(conn, chunk)` called at the end of every `build()` chunk. For each origin date T in the chunk and each signal block — calendar, crop-season, festival, gap-age, MSP, weather, futures (plus the price-history/state/arrivals/location blocks the build already carries) — the gate records the maximum source date the block's inputs actually contain for that origin and fails with `LeakageError` naming the feature, the origin date and the source date when any block's source date is later than the origin (`obs_date`/`trade_date`/`gap_end`/price `arrival_date` > T − AS_OF_LAG; MSP `effective_from`/`effective_to` window vs T; published-in-advance calendar tables must be date ≤ T or seeded). A clean chunk returns a gate report naming every block checked and its max source date; `build()` records the report.
5. **Schema + spec.** `db/migrations/036_wether...` (placeholder — name `036_weather_futures_features.up/down.sql`) adds the new columns to `features.price_features`, creates `features.futures_commodity_map`, adds the new features in `spec.py`, bumps `FEATURE_VERSION` v3 → v4, and `build.py::MIGRATION_PATH` list gains 036.

## Boundaries & Constraints

**Always:** INV-2 — every weather/futures input is dated on or before T − 1 (`obs_date <= T-1`, `trade_date <= T-1`, seasonal cumulatives via `v_weather_seasonal` are only taken as of the latest obs_date `<= T-1`); a missing series stays NULL with the explicit indicator (`futures_present = false`, `rh_mean_pct` NULL), never filled from another commodity, another region, or zero.

**Never:** never write a future-dated weather/futures row; never substitute another commodity's futures curve or another region's weather; never downgrade a leak to a warning or shift a leaking feature's date; never re-grain weather silently (district row wins when present, state row is the D4 Phase-B source of record); never write `market_intel.calendar_gaps` or `market_intel.msp_series`.

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-17 | RAIN_SERIES | state (or district) rainfall rows `obs_date <= T-1` | `rain_7d_mm` / `rain_30d_mm` trailing sums over obs rows in window; `rain_cum_year_mm` / `rain_cum_monsoon_mm` to the latest obs `<= T-1` | NULL when no weather row `<= T-1` |
| REQ-17 | TEMP_SERIES | temperature rows `obs_date <= T-1` | `tmax_c`, `tmin_c` latest value `<= T-1` | NULL when no weather row |
| REQ-17 | ANOMALY | prior years' weather fully present | `rain_cum_anomaly_pct`, `temp_cum_anomaly_c` vs mean of strictly prior years' same season window | NULL when no prior year covers the window |
| REQ-17 | WEATHER_LEAK | weather row at `obs_date = T` added | rows before the cut unchanged; no column reads it | gate fails if a feature reads it |
| REQ-18 | FUTURES_PRESENT | commodity has a mapped futures series with `trade_date <= T-1` | `futures_present = true`, `futures_last_price`, `futures_days_to_expiry`, `futures_basis_pct` | NULL features when last price missing |
| REQ-18 | FUTURES_MISSING | no futures series covers the commodity | `futures_present = false`, all futures features NULL | never substitutes another commodity's curve |
| REQ-19 | LEAK_FAIL | a feature carries a source date after the origin | build fails; message names the feature, the origin date and the source date | always fail, never warn |
| REQ-19 | GATE_REPORT | clean build | gate report lists calendar, crop-season, festival, gap-age, MSP, weather, futures (and the other blocks) checked | every block checked, not externals only |

</frozen-after-approval>

## Code Map

- `services/forecast/lab/ingest_weather.py` — read-only reference for the load; runs as-is (`--dry-run`, then approved real run). No code change needed unless `region_type` must be district.
- `db/migrations/036_weather_futures_features.up.sql` / `.down.sql` — `ALTER TABLE features.price_features ADD COLUMN IF NOT EXISTS` for the new weather/futures columns; `CREATE TABLE IF NOT EXISTS features.futures_commodity_map`; down drops them. Style of 035 (no ledger insert, `\set ON_ERROR_STOP on`).
- `services/forecast/features/spec.py` — `_weather()` (lines 316-345) becomes computable columns (or replaced by the compat definitions); new `_futures()` group; `FEATURE_GROUPS` gains `"futures"`; `FEATURE_VERSION` v3 → v4; `validate_specs()` must pass.
- `services/forecast/features/build.py` — `MIGRATION_PATH` list gains 036; temp source tables for weather and futures (loaded per chunk with `<= T-1` bounds); `_derived_exprs()` gains weather + futures expressions; `build()` calls the gate per chunk and stores the report.
- `services/forecast/features/gate.py` — new: `LeakageError`, `run_leakage_gate(conn, chunk)` covering calendar, crop-season, festival, gap-age, MSP, weather, futures, price-history, state, arrivals, location; returns the per-block report (block, rows checked, max source date).
- `services/forecast/features/metadata.py` — no change (metadata written from `spec.FEATURE_SPECS`).
- `services/forecast/tests/test_features.py` — `ZZTestCrop`/`ZZTestState` fixtures gain `features.weather_daily` rows and `features.futures_daily`/`futures_commodity_map` rows (deleted in `tearDownClass`); tests for REQ-17 series + anomaly + cut, REQ-18 present/missing/no-substitute, REQ-19 planted leak (build raises naming feature, origin, source date) and clean gate report; `test_18_schema_matches_spec` locks DDL ↔ spec.
- `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-weather-futures-leakage-gate-plan.md` — Results + Change log at closeout.

## Tasks & Acceptance

**Execution:**
- [x] `lab/ingest_weather.py --dry-run` — 2026-12-16: 27 states fetched × 2,541 days each (2020-01-01 → 2026-12-15), 0 rows written, exit 0. **Real NASA POWER upsert NOT run** — waits on the user's written approval (standing write policy).
- [x] `db/migrations/036_weather_futures_features.up.sql` + `.down.sql` — applied live 2026-12-16 (exit 0); 9 columns on `features.price_features`, `features.futures_commodity_map` seeded 3 rows.
- [x] `services/forecast/features/spec.py` — weather block computable; new `futures` group; `FEATURE_VERSION` v4; `AS_OF_LAG_DAYS = 1`.
- [x] `services/forecast/features/build.py` — weather + futures source loads and expressions (all `<= T-1`); gate called per chunk; report stored.
- [x] `services/forecast/features/gate.py` — leakage gate with block report and `LeakageError(feature, origin, source_date)`.
- [x] `services/forecast/tests/test_features.py` — fixtures + tests for the matrix, including `-k leakage`.
- [x] `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-weather-futures-leakage-gate-plan.md` — fill Results and Change log.

**Acceptance Criteria:**
- REQ-17: a district/state with a rainfall and temperature series exposes both with the cumulative seasonal anomalies, all dated on or before the origin.
- REQ-18: a commodity with no futures series has `futures_present = false` and all futures features NULL; a covered commodity exposes its curve; no substitute series.
- REQ-19: a feature planted with a source date after the origin fails the build naming the feature, the origin date and the source date; a clean build reports every signal block checked.
- `pytest services/forecast/tests/test_features.py -k leakage` passes after the plant is removed.

## Implementation Notes

- Live facts (2026-12-16, `127.0.0.1:5433/market_intel`): `features.weather_daily` 0 rows; columns: region_type (CHECK state/district), region_name, obs_date, rainfall_mm, temp_max_c, temp_min_c, source, ingested_at; PK (region_type, region_name, obs_date); `features.v_weather_seasonal` already computes `rainfall_cum_year_mm` and `rainfall_cum_monsoon_mm` cumulative to each obs_date (derive anomalies only from obs `<= T-1`). `features.futures_daily` 112 rows, all trade_date 2026-12-04, NCDEX codes: BAJRA, BARLEYJPR, CASTOR, CASTOROIL, COCUDAKL, COTTON, COTWASOIL, DHANIYA, GROUNDNUT, GUARGUM5, GUARKORMA, GUARSEED10, ISABGOL, JEERAMINI, JEERAUNJHA, KAPAS, MAIZE, PEPPER, RAINCHNNAI, SESAMESEED, STEELSCRAP, SUNOIL, TMCFGRNZM, YELLOWP; columns commodity, trade_date, contract_expiry, price, days_to_expiry, source; PK (commodity, trade_date, contract_expiry). No futures→commodity mapping table exists today.
- `lab/ingest_weather.py` fetches NASA POWER `PRECTOTCORR,T2M_MAX,T2M_MIN` for the mean coordinate of each state's coordinated markets (`market_intel.geo_entity`), upserts on the PK, maps −999 to NULL, and sleeps 1.5 s between states. Network must be requested for `power.larc.nasa.gov` (allowlist).
- The gate must not duplicate the build's SQL: define each block's source table + date column once and have both the loader bound and the gate read the same definition (the block's `latest_input` in `spec.py` names the allowed lag).
- `extreme_rain_flag` / `extreme_heat_flag`, `rain_growing_mm` / `rain_harvest_mm`, `rh_mean_pct` remain dormant NULLs this story; they are pre-existing spec columns, unchanged.

## Plan Change Log

- 2026-12-16 — plan created (story 2.3, baseline `7d2904d`); no code changed yet.
- 2026-12-16 — implemented: migration 036 applied live (additive DDL, exit 0); `spec.py` weather/futures computable + `FEATURE_VERSION` v4 + `AS_OF_LAG_DAYS=1`; `build.py` loads weather/futures signals into temp tables `chunk_signals`/`chunk_prov` with `<= T - SOURCE_LAG` bounds (`SOURCE_LAG = spec.AS_OF_LAG_DAYS`), one transaction per chunk, gate called before COMMIT (a violation rolls the chunk back); `gate.py` audits provenance (weather/futures) + derived blocks (price_history, gap_age, msp) and reports seeded blocks (calendar, crop_season, festival, location); gate report stored in `features.feature_runs.params->'leakage_gate'` (no schema change) and `summary["leakage_gate_blocks"]`. Deviations from plan text: map columns are `market_symbol`, `commodity_name` (plan wrote `marketsymbol`); `futures_days_to_expiry` is computed as `contract_expiry - trade_date`; the weather region is picked per origin from rows at `obs_date <= T - lag` (district row when that district has rows, else state). MSP is audited against T (lag 0) per the plan's "MSP effective_from/effective_to window vs T". Weather load real upsert deferred pending written approval.

## Review Triage Log

(none yet)

## Design Notes

- Weather grain: PRD §8 D4 names NASA POWER state-level as the Phase-B source of record; OQ-4 (state vs district grain) is carried open. The join reads a `region_type='district'` row with the same name when present, else the `region_type='state'` row — a later district load re-slices the same feature columns without renaming.
- Futures code mapping is explicit and small: an unmapped exchange code yields `futures_present = false` (honest missingness), never a fuzzy or substitute match.
- The gate failure message carries the feature name, the origin date and the source date (REQ-19); it raises and aborts the chunk transaction, never downgrades.
- Seasonal anomalies read only `obs_date <= T - 1`: rain anomaly = `v_weather_seasonal.rainfall_cum_monsoon_mm` at the latest obs vs the mean of the same month-day over strictly prior years; temp anomaly = mean `temp_max_c` from monsoon onset (Jun 1 of the monsoon year) to the latest obs vs the mean over the same window in prior years (each prior year's mean over its shifted window, ignoring years with no rows). `v_weather_seasonal` carries the monsoon-year total into off-season months (e.g. Jan 2026 shows monsoon-2025 cumulative), which the feature passes through unchanged.

## Verification

**Commands:**
- `cd services/forecast && .venv/bin/python lab/ingest_weather.py --dry-run` then the approved real run — bulk write to `features.weather_daily`.
- `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/036_weather_futures_features.up.sql`
- `cd services/forecast && .venv/bin/python -m pytest tests/test_features.py -k leakage -q`
- `cd services/forecast && .venv/bin/python -m pytest tests/test_features.py -q`

**Results:** 2026-12-16, on `127.0.0.1:5433/market_intel` (the permanent CropFresh DB; live preflight `market_intel|2020-01-01|…` re-checked before the runs):
- Migration 036 up applied live: exit 0 (`ALTER TABLE`, `CREATE TABLE`, `CREATE INDEX`, `INSERT 0 3`, `COMMIT`); 9 new `price_features` columns and 3 seeded map rows confirmed via `information_schema`/count. Down/up round-trip inside a rolled-back transaction: after down 0 of the 9 columns, after up 9, `ROLLBACK` (live schema untouched).
- Full file `pytest services/forecast/tests/test_features.py -q` on the final code → **41 passed in 1068.10s (17:48)**, exit 0. Includes REQ-17 weather+anomaly math, REQ-18 mapped/unmapped futures, WEATHER_LEAK plant ignored, LEAK_FAIL `LeakageError` naming feature/origin/source, clean-build gate report for all 11 blocks. Synthetic ZZ fixtures cleaned up (0 rows left in weather_daily/futures_daily/map/price_features for the ZZ scope).
- `pytest tests/test_features.py -k leakage -q` → **4 passed in 364.40s** (test_16, test_36, test_37, test_38; first green run after the MSP lag fix, before the futures fixture re-anchor — all four re-passed on the final code inside the 41-test run above and in the 4-test rerun `-k "test_32 or test_33 or test_37 or test_38"` → 4 passed in 230.18s).
- Flagged subset on the final code (`-k "test_32 or test_33 or test_34 or test_35 or test_14 or test_18 or test_24"`) → **7 passed, 34 deselected in 326.03s** (exit 0).
- `lab/ingest_weather.py --dry-run` → exit 0 in ~37s, 27 states × 2,541 days each (2020-01-01 → 2026-12-15), 0 rows written. Real upsert **not run** (awaits the user's written approval per the standing write policy).
- The first `-k leakage` run caught a real gate bug: MSP's effective window starts on the origin date and the gate's lag-1 rule rejected it; MSP is now audited against T (lag 0) per this plan's "MSP effective_from/effective_to window vs T", then green — the gate demonstrably fails a leaky build.
