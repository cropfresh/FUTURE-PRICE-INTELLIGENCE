# Phase 2/3 — Leakage-Safe Feature Pipeline (v3)

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-12-12
**STATUS EVIDENCE:** 2026-12-12 — v3 build re-ran over **8,136,876** Phase 1 aggregate rows (`phase1_build.py --aggregates`, 3m50s): Ragi×Karnataka **4,270** rows, run **123**, `feature_version = 'v3'`, date range 2020-01-01…2026-12-11. Leakage audit on those rows: **0** `price_lag_1d` mismatches against the aggregate at `T−1`, **0** rows with `days_since_last_obs < 1`, **0** future-dated rows; 800/800 sampled `roll_mean_7d` values recomputed exactly from the aggregates. `tests/test_features.py` → `Ran 29 tests … OK` on the dev DB. Full one-state population is running as job `feature-store-karnataka` (154 commodity chunks); the 2,291-chunk all-India store remains an hours-long job, see "Open items".

Builds on Phase 1 (`PHASE_1_DATA_FOUNDATION.md`): keys and prices come from
`public.daily_mandi_price_aggregates`, resolved through `commodity_master`,
`state_master`, `district_master` and `mandi_master`. There is exactly one
canonical commodity/mandi vocabulary — no parallel dims.

## Critical rule: no future leakage

A feature row for `price_date = T` reads only source rows with
`arrival_date <= T − 1` (AS_OF_LAG = 1; see `spec.py`). Consequences:

- The row's own day is the label; it is never an input.
- Rolling windows are trailing RANGE frames on a day integer
  ([T−w, T−1] over observed rows; gap-tolerant; never centred, never
  full-dataset statistics).
- Exact-date lags are NULL when that date is unobserved (no forward fill).
- Calendar features are pure functions of T; crop, festival and geometry
  tables are published in advance and carry no price information.
- Train rows always precede validation/test rows (`spec.temporal_split`).

## Feature groups (v2, 87 spec-validated columns)

| Group | Count | Features | Latest input |
|---|---|---|---|
| price_history | 39 | lags 1/3/7/14/30/90/365d; last_known_price; days_since_last_obs; trailing mean/std/min/max/obs_count for 7–365d windows; pct-change 1d/7d; momentum 7-30/30-90; CV 7d/30d; spread | T−1 (pct-change 1d: T−2, 7d: T−7) |
| state_pooled | 4 | commodity+state trailing mean 7d/30d, obs_count_7d, mandis_reporting_7d | T−1 |
| seasonality | 20 | dow/dom/doy/woy/month/quarter; Indian FY + fin_month; Fourier 1–2; sowing/harvest/marketing flags + crop_calendar_known; days to next/since prev festival; national + state festival ±3d flags | T |
| arrivals | 6 | last, avg 7d/30d, pct_change_7d, vol_30d, missing_7d — wired to `arrival_quantity` (all NULL in this feed; missing flag TRUE) | T−1 (pct-change: T−14) |
| weather | 9 | rain 7d/30d, tmax/tmin, rh, growing/harvest-window rain, extreme flags — dormant NULL until a source lands (NULL = unknown, never known-clear) | T−1 |
| location | 4 | region_cluster (2° lat/lon grid), 5-nearest-mandi (≤150 km) pooled trailing mean 7d/30d + obs_count_7d | T−1 (cluster: T) |
| market_structure | 6 | variety_last, grade_last (raw, read-only), completeness_90d, freshness_days, mandi_type (dormant) | T−1 |

Per-feature definitions, dtypes, windows, availability dates and null
policies live in `features/spec.py` (single source of truth) and are written
to `features.feature_metadata` on every build.

## Missing-data strategy

- Feature rows exist only on observed aggregate dates — rows are never
  invented for unobserved dates.
- Exact-date lags: NULL when that date is unobserved (no forward fill).
- Rolling windows: computed over observed rows only; min-periods
  (7d→3, 14d→5, 30d→10, 90d→30, 365d→60; std needs ≥2) else NULL.
- Duplicates: resolved upstream by Phase 1 (median of the day's rows).
- Arrivals: NULL columns + `arrivals_missing_7d` flag (feed has none).
- Weather: NULL columns + flags until a source exists.
- Staleness surfaces explicitly via `days_since_last_obs` and
  `freshness_days` (days since last `ingested_at`).

## Schema (db/init/010_phase2_feature_pipeline.sql)

- `features.price_features` — PK `(commodity_id, state_id, district_id,
  mandi_id, price_date)`; FKs to the Phase 1 masters; `feature_version`,
  `generated_at`; Timescale hypertable when the extension is present.
  Indexes: (commodity_id, state_id, price_date), (mandi_id, price_date).
- `features.crop_calendar` — sowing/harvest/marketing month arrays per
  commodity (state-specific rows override national defaults).
- `features.festival_calendar` — national + state festival dates 2020–2027.
- `features.mandi_neighbours` — 5-NN graph (≤150 km) from mandi_master
  geometry; rebuilt each run.
- `features.feature_metadata` — one row per feature column (from spec.py).
- `features.feature_runs` — run log (params, rows_written).

Supersedes the v1 layout of `008_feature_store.sql` (its derived dim/alias
tables were retired during the v2 migration. Since 2026-11-26, 010 creates
tables `IF NOT EXISTS` and never drops them — the feature store is permanent
across builds and restarts; an interrupted build resumes by upsert. Raw
`mandi_prices` is never touched).

## Reproduce

```bash
cd services/forecast
# full build (hours): all commodities
.venv/bin/python -m features.build            # module CLI, if wired
# or scoped:
DATABASE_URL=... .venv/bin/python -c \
  "from app.db import connect; from features import build; \
   build(connect(), commodities=['Ragi (Finger Millet)'], states=['Karnataka'])"
```

Idempotent upsert (ON CONFLICT DO UPDATE on the 5-key); re-runnable scoped
or full; metadata + run log written every build.

## Tests (tests/test_features.py — 23)

Leakage perturbation (mutate + delete sources ≥ T_cut, rebuild the full
raw→aggregates→features chain, require byte-identical earlier rows);
trailing-window and exact-lag hand checks over gap series; missing dates;
duplicates (Phase 1 median); **Ragi×Karnataka** (one canonical id for all
Ragi spellings; row count == distinct aggregate pairs; per-mandi trailing
mean equals the aggregates) and **Tomato×Karnataka** (latest feature date ==
latest aggregate date — no invented rows past the feed gap); schema locked
to spec; metadata persistence; temporal split ordering; dormant families;
neighbour pooling; region_cluster; version tagging.

## Open items

- Full-store rebuild (all 362 commodities) after the v2 re-point — job
  `phase2-full-rebuild` started 2026-11-26 15:51 IST (2,535 chunks, 25,565
  neighbour edges, 0 seed skips). Final row count, full-suite run, checksum
  diff and leakage probe are recorded in PLAN.md §13 when it completes.

## Known limitations (recorded 2026-11-26 — Phase 2 close-out)

- **Arrivals are absent across the feed** — `arrival_quantity` IS NOT NULL
  on 0 of 4,108,636 rows of `daily_mandi_price_aggregates` (probe
  2026-11-26); every arrivals column is dormant with `arrivals_missing_*`
  flags set. Arrivals must never be silently imputed: wiring a real source
  or imputing is a spec change and needs explicit approval.
- **1,384 mandis lack geometry** → NULL neighbour/cluster features
  (coordinates are never guessed); Phase 2 geo-backfill candidate.
- **Karnataka feed coverage stops 2026-04-17/18 for Ragi, Tomato and
  Onion** — max aggregate dates: Tomato (KA) 2026-04-18, Onion (KA)
  2026-04-18, Ragi (KA) 2026-04-17, while Beans (KA) and all four
  commodities in other states flow to 2026-11-26 (probe 2026-11-26). This
  corrects the earlier chat note: the cutoff is Karnataka-specific, also
  hits Ragi, and Beans keeps flowing. Forecasts for the affected pairs must
  carry the stale flag and are never shown as live (AGENTS.md §6 rule 2).
- **Weather has no upstream source**; columns dormant as flagged.
