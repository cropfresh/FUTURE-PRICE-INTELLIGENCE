# Phase 1 — Data foundation (commodity master, mandi master, data quality)

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-26
**STATUS EVIDENCE:** `db/init/009_phase1_data_foundation.sql` applied to the permanent DB (127.0.0.1:5433/market_intel); `scripts/phase1_build.py --masters/--dq/--aggregates` executed 2026-11-26 → 6,497 mandis, 85,380 DQ pairs, 4,108,636 daily aggregate rows; `.venv/bin/python -m unittest discover -s tests -t .` → `Ran 118 tests — OK` (32 Phase 1 tests included).

Implements the data-quality and master-data foundation proposed in
`docs/forecasting/PHASE_0_AUDIT.md` so forecasts can be trained per commodity
and state, with mandi-level detail where data quality allows.

## What was built

**Migration `db/init/009_phase1_data_foundation.sql`** (idempotent, additive
only — raw `mandi_prices` rows are never modified or deleted):

| Object | Purpose |
| --- | --- |
| `state_master` | one row per normalized state, stable `state_id` |
| `district_master` | districts per state, `ON DELETE CASCADE` from state |
| `commodity_master` | one canonical row per `fpi_norm` commodity group |
| `commodity_alias` | every raw spelling mapped to its canonical commodity |
| `mandi_master` | mandi per state: district, lat/lon from `mandi_geo`, `geo_matched`, `is_active` (30-day window), `data_quality_status` |
| `commodity_mandi_data_quality` | one row per (commodity, mandi) pair: first/last date, observation and missing-day counts, duplicate / non-positive / outlier / missing-component rates, staleness, thin-history flag, 0–100 `data_quality_score` |
| `daily_mandi_price_aggregates` | one row per (commodity, mandi, day): min/max across the day's variety and grade rows, median modal price, observation count, outlier and stale flags, copied DQ score |
| `fpi_norm(text)` | SQL mirror of the Python name normalization used by every join |

**Python package `services/forecast/app/phase1/`**:

- `normalize.py` — `normalize_name()` (lowercase, collapse whitespace, drop
  spaces beside parentheses) mirrors `fpi_norm()` exactly; `group_by_norm()`
  and `choose_canonical()` pick the canonical display name as the most
  frequent raw spelling (ties → alphabetical). `COMMODITY_ALIAS_OVERRIDES`
  handles the feed's known marketing names.
- `build_masters.py` — builds the four master tables from raw data; scoped
  (`commodity=`) builds touch only that commodity's rows.
- `dq.py` — pair-level data-quality pipeline; outliers use a robust z-score
  (median/MAD) over a trailing window so one bad day cannot flag the history.
- `build_aggregates.py` — daily aggregation from `mandi_prices`.
- `reports.py` — commodity-state coverage table and name-consistency report.

**CLI `services/forecast/scripts/phase1_build.py`**:

```bash
cd services/forecast
DATABASE_URL="postgres://cropfresh:<POSTGRES_PASSWORD from .env>@localhost:5433/market_intel" \
  .venv/bin/python scripts/phase1_build.py --all          # masters + dq + aggregates + report
  .venv/bin/python scripts/phase1_build.py --masters      # any subset works
```

## Data-quality checks implemented

1. Missing dates (expected days vs observed days per pair, 30-day gap rule)
2. Duplicate records (same commodity/mandi/day/variety/grade)
3. Zero or negative prices (min/max/modal)
4. Extreme outliers (robust z over trailing window; `max(0, |z| - 3)` penalty)
5. Missing modal/minimum/maximum components
6. Inconsistent units (kgs-vs-quintal style outliers feed the outlier rule)
7. Inconsistent commodity names (386 raw spellings → 362 canonical groups)
8. Inconsistent mandi names (`fpi_norm` join to masters and `mandi_geo`)
9. Stale data (`is_stale` on the pair, no arrivals in the last 30 days)
10. Commodities with too little history (`thin_history`)

Every check feeds the single 0–100 `data_quality_score`:
100 − 35·missing − 15·duplicates − 10·non-positive − 10·missing-components
− 15·outliers − 10·stale − 5·thin, floored at 0.

## Build results (2026-11-26, permanent DB)

- Raw input: `mandi_prices`, 4,262,290 rows, 2023-01 → 2026-11-26 (2024 and
  2026-05→2026-10 absent — flagged, never hidden; see Phase 0 audit).
- Masters: 30 states, 632 districts, 6,497 mandis (637 active in the last
  30 days, 5,113 geo-matched against `mandi_geo`).
- Commodities: 386 raw spellings → 362 canonical commodities, 386 aliases.
  Example from the audit: "Ragi (Finger Millet)" (1,490 rows) and
  "Ragi(Finger Millet)" (2 rows) now share one canonical commodity.
- DQ and aggregate rows built 2026-11-26: 85,380 commodity×mandi quality
  pairs, 4,108,636 daily aggregate rows. Sample coverage (Karnataka):
  Beans 51 mandis / score 58.5, Onion 62 / 58.7, Ragi 73 / 64.3,
  Tomato 70 / 57.5; 21 commodities carry multiple raw spellings; 1,384
  mandis lack geo coordinates. Regenerate anytime with `--report`.

## Performance note

`build_masters.py` derives `is_active` from a `MATERIALIZED` CTE (distinct
mandi/state norms over the last 30 days, one scan) instead of a correlated
`EXISTS` — the correlated form re-scans all 4.26M raw rows once per mandi
(~4,900 scans) and does not finish in practical time.

## Tests

`.venv/bin/python -m unittest discover -s tests -t .` — Phase 1 modules:
`test_phase1_normalize` (normalization + live SQL parity of `fpi_norm`),
`test_phase1_dq` (pure DQ logic), `test_phase1_reports` (pure rollups +
report SQL against synthetic ZZRep* rows), `test_phase1_aggregates` (real
builders against synthetic ZZPhase1* rows; real data only ever read, fixtures
removed in `tearDownClass`).
