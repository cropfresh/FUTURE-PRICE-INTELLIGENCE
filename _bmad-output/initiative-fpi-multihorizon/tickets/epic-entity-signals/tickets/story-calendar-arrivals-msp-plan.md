---
title: 'Calendar, crop-season, festival, gap-age, arrivals-presence and MSP features join by origin date'
type: feature
ticket: '2'
created: '2026-12-16'
status: built
baseline_revision: '0ab337f'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: []
review_loop_iteration: 0
followup_review_recommended: false
context:
  - db/migrations/024_entity_exogenous.up.sql
  - services/forecast/app/phase2/quality.py
  - services/forecast/features/spec.py
  - services/forecast/features/build.py
  - services/forecast/tests/test_features.py
warnings: []
deferred: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Traces:** REQ-14, REQ-15, REQ-16, INV-2, INV-3, OKR-3

**Problem:** `features.price_features` already carries calendar, crop-season, festival and arrivals-aggregate signals, but REQ-14/15/16 are only partly exposed: there is no `days_to_month_end`, no gap-age feature reading the gap ledger (`market_intel.calendar_gaps`), no arrivals-presence flag, and no MSP floor or price-to-MSP ratio (the `market_intel.msp_series` table holds 24 commodities for FY 2025-26 and is unread). Without these the cheap origin-anchored signals the model portfolio names are missing and missing arrivals cannot be told apart from unreported ones.

**Approach:** Add five feature columns to `features.price_features` through the existing spec → build → migration pipeline (`features/spec.py`, `features/build.py`, new `db/migrations/035_feature_origin_signals.up/down.sql` applied by `ensure_schema`): `days_to_month_end`; `gap_age_days` from `market_intel.calendar_gaps` (read-only, series matched by names through the masters); `arrivals_present` (observed arrival at T-1, never zero-filled); `msp_floor_inr_qtl` from `market_intel.msp_series` where the marketing season covers T; `price_to_msp_ratio` = `last_known_price / msp_floor_inr_qtl` only when both exist. Crop-season phase stays the existing four season booleans + `crop_calendar_known`; festival stays the existing next/previous day counts (national or the row's state).

## Boundaries & Constraints

**Always:** INV-2 — every input is dated on or before the origin; price-derived inputs anchor at T-1 (`last_known_price`), calendar/crop/festival are pure functions of T, MSP is the published policy floor with `effective_from <= T <= effective_to`, gap age only reads gaps whose `gap_end < T`. INV-3 — a missing arrival quantity stays NULL (never zero, never imputed); `arrivals_present = false` implies `arrivals_last IS NULL`.

**Never:** never write `market_intel.calendar_gaps` (built by epic-data-truth story 3); no weather/futures features (story 2.3); no fuzzy or inferred MSP commodity matching (exact lower-case name match only, unmatched commodities get NULL); no falling back to a neighbouring marketing season when none covers T; no change to existing feature definitions or names.

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-14 | CALENDAR | any row at T | `days_to_month_end` = last day of T's month − T (0 on month end) | always computed |
| REQ-14 | GAP_AGE | gap ledger row for the series with `gap_end < T` | `gap_age_days` = T − latest such `gap_end` | NULL when no gap for the series before T |
| REQ-14 | GAP_LEAKAGE | gap row with `gap_end >= T_cut` added | rows before T_cut byte-identical | none |
| REQ-15 | ARRIVALS_MISSING | no arrival quantity observed at T-1 | `arrivals_present = false`, `arrivals_last IS NULL` | never zero |
| REQ-15 | ARRIVALS_PRESENT | arrival quantity observed at T-1 | `arrivals_present = true`, `arrivals_last` = quantity | — |
| REQ-16 | MSP_COVERED | MSP series matches commodity and covers T | `msp_floor_inr_qtl` = `msp_inr_qtl`; `price_to_msp_ratio` = last_known_price / floor when both exist | ratio NULL when price NULL |
| REQ-16 | MSP_UNCOVERED | no matching series or T outside `effective_from..effective_to` | `msp_floor_inr_qtl IS NULL`, `price_to_msp_ratio IS NULL` | no substituted floor |

</frozen-after-approval>

## Code Map

- `services/forecast/features/spec.py` — `FEATURE_GROUPS` (line 381; add `"policy"`), `_g()` helper, `_seasonality()` (lines ~200-275), `_arrivals()` (lines ~277-299), `FEATURE_SPECS` tuple (~line 340), `validate_specs()` (line 394) — declare the 5 new features with dtype, latest input date and null policy; `test_18_schema_matches_spec` enforces DDL ↔ spec.
- `services/forecast/features/build.py` — `MIGRATION_PATH` (~line 29) becomes a list [014, 035]; `ensure_schema()` (~line 39); `_TEMP_TABLES` (~line 105) add `gap_src(mandi_id integer, day_value integer)` temp table; `_win_exprs()` (~line 187) — add `l1.arrivals IS NOT NULL AS arrivals_present`; `_rolled_exprs()` (~line 230) — pass through; `_derived_exprs()` (~line 290) — final SELECT expression map keyed by feature name; `build()` (~line 540) — load gap_src per commodity chunk and pass MSP params (`msp_floor` computed in SQL or via per-chunk lookup: use a temp/params approach: commodity name via `commodity_master.commodity_name` in `_crop_params` or a small `_msp_floor(conn, cid)` params not possible per-date → join in SQL against `market_intel.msp_series` by commodity name from `public.commodity_master cm JOIN ... ON cm.commodity_id = %(cid)s AND lower(cm.commodity_name) = lower(m.commodity) AND m.effective_from <= s.price_date AND s.price_date <= m.effective_to`).
- `db/migrations/035_feature_origin_signals.up.sql` / `.down.sql` — `ALTER TABLE features.price_features ADD COLUMN IF NOT EXISTS` for the 5 columns; down drops them. Same style as 014 (no ledger insert, `\set ON_ERROR_STOP on`).
- `services/forecast/features/metadata.py` — no change; metadata is written from `spec.FEATURE_SPECS`.
- `services/forecast/tests/test_features.py` — fixtures use synthetic `ZZTestCrop`/`ZZTestState`; add fixture rows in `calendar_gaps` and `msp_series` for `ZZTestCrop` (deleted in tearDownClass), plus tests for each matrix row.
- `db/migrations/024_entity_exogenous.up.sql` — read-only reference for `msp_series`, `crop_calendar`, `festival_calendar` and `calendar_gaps` (from 018) definitions; do not modify.
- Live facts (2026-12-16, port 5433): `market_intel.calendar_gaps` 0 rows; `market_intel.msp_series` 24 commodities (FY 2025-26, `msp_inr_qtl`, `effective_from`, `effective_to`), 7 names match `public.commodity_master.commodity_name` case-insensitively (Copra, Groundnut, Mustard, Paddy (Common), Safflower, Sunflower, Wheat); `features.arrival_availability` 120,908 rows all `has_arrivals=false`; all 31.8M `mandi_prices.arrivals_tonnes` NULL. `calendar_gaps` columns: state_name, district_name, market_name, commodity_name, gap_start, gap_end, gap_days, gap_class.

## Tasks & Acceptance

**Execution:**
- [ ] `db/migrations/035_feature_origin_signals.up.sql` + `.down.sql` — additive columns for the 5 features — DDL must match spec.
- [ ] `services/forecast/features/spec.py` — declare the 5 features (and `"policy"` group) — single source of truth.
- [ ] `services/forecast/features/build.py` — compute the 5 features; apply 035 in `ensure_schema`; load `gap_src` read-only — the build.
- [ ] `services/forecast/tests/test_features.py` — fixtures + tests for calendar month-end, gap age, arrivals presence, MSP covered/uncovered, leakage of future gap rows — the matrix.
- [ ] `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-calendar-arrivals-msp-plan.md` — fill Results and Change log — closeout.

**Acceptance Criteria:**
- REQ-14: WHEN the build writes a row at origin T, the row shall carry `days_to_month_end`, `gap_age_days`, the existing crop-season flags and festival day counts.
- REQ-15: WHEN no arrival quantity is observed at T-1, the row shall have `arrivals_present = false` and every arrival quantity column NULL.
- REQ-16: WHEN an MSP series matching the commodity covers T, the row shall carry the floor and (when a price exists) the ratio; WHEN none covers T both shall be NULL.

## Implementation Notes

- 2026-12-16 — `db/migrations/035_feature_origin_signals.up/down.sql` added (5 additive columns on `features.price_features`; down also removes their `feature_metadata` rows). `build.ensure_schema()` now applies `MIGRATION_PATHS = (014, 035)` on every build; the first test build applied 035 to the dev DB (additive DDL only).
- `services/forecast/features/spec.py`: new group `policy`; features `days_to_month_end` (seasonality, smallint, T), `gap_age_days` (seasonality, integer, T-1), `arrivals_present` (arrivals, boolean, T-1), `msp_floor_inr_qtl` (policy, numeric, T), `price_to_msp_ratio` (policy, numeric, T-1). 114 features total.
- `services/forecast/features/build.py`: temp table `gap_src(mandi_id, day_value)` loaded per commodity chunk from `market_intel.calendar_gaps` through `state_master`/`district_master`/`mandi_master`/`commodity_master` norms (`fpi_norm`); `gap_age_days` = `T - max(gap_end)` over `gap_end < T` (NULL when none). MSP via `LEFT JOIN LATERAL` on exact lower-case commodity name + `effective_from <= T <= effective_to`, latest `effective_from` wins; ratio via `_ratio(r.last_known_price, msp.msp_inr_qtl)`. `arrivals_present = l1.arrivals IS NOT NULL`.
- Crop-season phase kept as the existing four season booleans + `crop_calendar_known`; festival kept as the existing next/previous day counts (30-day window, national or row's state) — both already met REQ-14, no new columns.
- Tests (services/forecast/tests/test_features.py): fixtures gain a `calendar_gaps` row (M1 series, 2026-01-04..06) and an `msp_series` row (`ZZTestCrop`, floor 100, 2026-01-01..2026-03-31), both deleted in tearDownClass; tests 27–31 cover month-end, gap age, future-gap leakage, arrivals presence (incl. positive case via aggregate arrival update + restore), MSP covered/uncovered.
- Live DB check after tests (2026-12-16): 5 columns present; `arrivals_present=false AND arrivals_last IS NOT NULL` → 0; `price_to_msp_ratio IS NOT NULL AND msp_floor_inr_qtl IS NULL` → 0; `price_features` 43,614 rows (live arrivals feed is empty so `arrivals_present` true count is 0; no built row currently matches a real MSP commodity by exact name — e.g. 'Ragi (Finger Millet)' vs 'Ragi'); synthetic fixtures cleaned (0 rows left). Rolled-back down+up check of 035 passed (`ALTER TABLE`, `DELETE 5`, `ALTER TABLE`, `ROLLBACK`).

## Plan Change Log

- 2026-12-16 — plan written, implemented and closed in one session; no scope change. Middle of session diverted to the standing doc rule (AGENTS.md §6 rule 7) and resumed.
- 2026-12-16 — 035 verified live on `postgres://cropfresh@127.0.0.1:5433/market_intel`: the 5 columns (`days_to_month_end`, `gap_age_days`, `arrivals_present`, `msp_floor_inr_qtl`, `price_to_msp_ratio`) are present on `features.price_features`; no code change.

## Review Triage Log

Review lens: Quick (pinned). Subagents are refused in this harness, so `lenses_ran` stays `[]`; review done inline (inspection only):
- gap_age ignores gaps with `gap_end >= T` → leakage test 29 passes. Verdict: ok.
- MSP match is exact lower-case only (7/24 series match live); unmatched commodities remain NULL, no fuzzy guess. Verdict: low/accepted, listed open.
- ratio uses `last_known_price` (T-1), not T modal_price (leakage contract). Verdict: ok.
- down removes columns + metadata rows; rolled-back down/up verified. Verdict: ok.
- gap_src load filters `gap_end IS NOT NULL` and joins via master norms; rows for mandis outside the chunk never match the correlated subquery. Verdict: ok.

## Design Notes

- Gap series key: `market_intel.calendar_gaps` is keyed by names. Load a build-scoped temp table `gap_src(mandi_id, day_value)` once per commodity chunk: join `calendar_gaps` to `state_master.state_name`, `district_master.district_name`, `mandi_master.mandi_name`, `commodity_master.commodity_name` for the chunk's `commodity_id`; store `gap_end` as day integer. `gap_age_days` = `s.day_value - max(gap_src.day_value) FILTER (WHERE gap_src.day_value < s.day_value)` for the row's mandi (NULL when none). Gaps with `gap_end >= T` are excluded by the `< s.day_value` predicate, so future gap rows never change earlier rows (leakage test stays green).
- MSP: correlated scalar subquery in the chunk SELECT: `(SELECT m.msp_inr_qtl FROM market_intel.msp_series m JOIN public.commodity_master cm ON cm.commodity_id = %(cid)s WHERE lower(cm.commodity_name) = lower(m.commodity) AND m.effective_from <= s.price_date AND s.price_date <= m.effective_to ORDER BY m.effective_from DESC LIMIT 1)` — NULL when nothing covers T. If overlapping series ever appear, latest `effective_from` wins (deterministic). `price_to_msp_ratio` = `last_known_price / NULLIF(msp_floor_inr_qtl, 0)`.
- `arrivals_present` = `l1.arrivals IS NOT NULL` (observed arrival at T-1); `arrivals_last` is already `l1.arrivals`, so false ⇒ NULL holds by construction and a test locks it.
- MSP matching today covers 7 of 24 series by exact name (5 commodities missing in `commodity_master` spelling differences, e.g. "Paddy Grade - A" vs "Paddy"); unmatched commodities honestly stay NULL and are listed as an open item rather than mapped by guess.
- Open assumptions (auto mode): MSP uses `last_known_price` (T-1) as the price side of the ratio, not T's modal_price (leakage contract); crop-season phase = existing flags; festival window stays 30 days.

## Verification

**Commands:**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_features.py -q` -- expected: all pass, including new tests
- after the test build: `SELECT count(*) FROM features.price_features WHERE arrivals_present = false AND arrivals_last IS NOT NULL` -- expected 0; `SELECT count(*) FROM features.price_features WHERE price_to_msp_ratio IS NOT NULL AND msp_floor_inr_qtl IS NULL` -- expected 0

**Results (2026-12-16):**
- `cd services/forecast && .venv/bin/python -m pytest tests/test_features.py -q -x` → **34 passed in 401.48s** (exit 0).
- `bad_arrivals` = 0, `bad_ratio` = 0, 5 new columns present; synthetic gap/MSP fixtures left 0 rows.
- Rolled-back down+up of 035 succeeded; live state keeps the 5 new columns.
