---
tracker_id: ""
type: initiative
title: "Advisory multi-horizon FPI forecasts: 7 to 180 days, honest per-horizon accuracy"
parent: ""
covers: []
okrs: [OKR-1, OKR-2, OKR-3, OKR-4, OKR-5, OKR-6]
sources:
  - _bmad-output/initiative-fpi-multihorizon/brief-multihorizon-redesign.md
  - PLAN.md
  - AGENTS.md
  - docs/market-intelligence/03-DATA-MODEL.md
  - docs/market-intelligence/04-API-CONTRACT.md
  - docs/market-intelligence/07-TICKET-FPI-003.md
companions:
  - _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md
  - _bmad-output/initiative-fpi-multihorizon/horizon-policy.md
  - _bmad-output/initiative-fpi-multihorizon/model-portfolio.md
  - _bmad-output/initiative-fpi-multihorizon/api-contract.md
after: []
risk: high
---

# Initiative — Advisory multi-horizon FPI forecasts

## Description

CropFresh's price advisory stops at 30 days and reports accuracy that cannot be compared across horizons. This initiative takes the platform to advisory forecasts at 7, 14, 30, 60, 90, 120 and 180 days, each served by a model trained directly on that horizon, selected by walk-forward evidence, with a P10–P90 band, a named champion, and accuracy reported per horizon against the naive baseline. Perishables are refused beyond their safe horizon rather than forecast.

## Outcome

A farmer or analyst asks for a commodity and mandi at any of the seven horizons and receives an advisory point forecast, its uncertainty band, the champion behind it, the data date it rests on, and the measured accuracy of that champion at that horizon — or a stated reason the horizon is not offered for that crop.

## OKRs

| OKR | Measure | Baseline (2026-12-14) | Passable | Good | Excellent |
| --- | --- | --- | --- | --- | --- |
| OKR-1 Advisory accuracy by horizon (CAP-3, CAP-4) | MAPE per served horizon against its published floor | Live 19.46 % at 1–3 d (n=356), 17.37 % at 4–7 d (n=203), pooled 19.0 %; no live row beyond 7 d; backtest medians 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d | ≤ 10 % at 7 d, ≤ 12 % at 30 d, ≤ 15 % at 90 d, ≤ 18 % at 180 d on walk-forward splits | Every served horizon meets its floor and beats its naive baseline in the same run | Not stated — OQ-1 |
| OKR-2 Evaluation honesty (CAP-1) | Share of scored forecasts carrying percent error, bias, direction and bucket | 559 rows; 0 null `pct_error`, 1 null `direction_correct`; live and backtest error never reconciled | 100 % of scored rows carry all four fields | 100 % plus a published diagnostic naming the live-versus-backtest divergence cause | Not stated — OQ-1 |
| OKR-3 Data continuity (CAP-1, CAP-2) | Top-200 series reaching 24 of the last 26 months | 0 of 200; maximum 19 months; May, Jun, Aug, Sep, Oct 2026 empty | SLI reported daily and every missing day classified as verified upstream gap or ingestion gap | Every top-200 series not covered by a verified upstream gap reaches 24 of 26 months | Not stated — OQ-1 |
| OKR-4 Store reconciliation (CAP-1) | Row-count delta between the marts and the canonical price store | Mart sum 28,331,822 against store 28,346,419 — 14,597 rows behind | Delta zero after each rebuild | Delta zero and no farmer-facing read against the legacy table | Not stated — OQ-1 |
| OKR-5 Endpoint health (CAP-5) | HTTP status and latency per documented endpoint | API not running at measurement; `/admin/health` docstring records tens of seconds | All endpoints 200 inside their budgets | Same, with `/admin/health` under 2 s | Not stated — OQ-1 |
| OKR-6 Champion coverage (CAP-3) | Served (entity, horizon) pairs with a recorded out-of-time champion | 1,054 entity pairs and 8,553 horizon pairs recorded; LightGBM champions 119 of 1,054; no GBDT champion at any horizon bucket | 100 % of served pairs carry a champion from out-of-time validation | Every served pair's champion is at or below its naive baseline, or the baseline is served | Not stated — OQ-1 |

## Capabilities

| ID | Capability / Workstream | Owning Children | OKRs Moved |
| --- | --- | --- | --- |
| CAP-1 | Data truth and ingestion continuity: evaluation integrity, identity and duplicates, gap ledger, store reconciliation, continuity SLI, canonical read paths (Phase A) | `epic-data-truth` (4 stories) | OKR-2, OKR-3, OKR-4 |
| CAP-2 | Entity hierarchy and leakage-safe signals: product and geography dimensions, storability eligibility, calendar and crop-season features, MSP, weather, futures (Phase B) | `epic-entity-signals` (3 stories) | OKR-3, OKR-1 |
| CAP-3 | Multi-horizon engine: direct per-horizon models, six-family portfolio, quantile intervals, reconciliation, per-entity champion (Phase C) | `epic-horizon-engine` (3 stories) | OKR-1, OKR-6 |
| CAP-4 | Horizon policy and gates: 180-day cap, crop-class ceilings, per-horizon floors, spec artifacts changed together (Phase D) | `epic-horizon-policy` (2 stories) | OKR-1 |
| CAP-5 | API and dashboard contract: forecast, commodities, accuracy breakdown, context, health, horizon chips (Phase E) | `epic-api-contract` (3 stories) | OKR-5 |
| CAP-6 | Verification and closeout: leakage, API contract, unit and walk-forward checks, debris sweep, benchmark report (Phase F) | `epic-verification` (1 story) | OKR-1, OKR-5 |

## Requirements

- **REQ-01** (CAP-1): The evaluation job shall persist percent error, signed bias, directional outcome, and horizon bucket for every scored forecast.
- **REQ-02** (CAP-1): IF a scored forecast lacks error metrics, THEN the platform shall backfill them from observed prices before publishing accuracy.
- **REQ-03** (CAP-1): The platform shall publish a reproducible diagnostic that names the measured cause of any live-versus-backtest error divergence.
- **REQ-04** (CAP-1): The platform shall resolve every raw market spelling to exactly one market identity before storing a price row.
- **REQ-05** (CAP-1): IF two source files carry one business key, THEN the platform shall keep one price row and record the duplicate.
- **REQ-06** (CAP-1): The platform shall retain source-file provenance for each price row when multiple sources contribute the same business key.
- **REQ-07** (CAP-1): The platform shall record each missing calendar day as a verified upstream gap or an ingestion gap.
- **REQ-08** (CAP-1): The data-quality, gap-ledger, and aggregate stores shall report row counts equal to the canonical price store.
- **REQ-09** (CAP-1): The platform shall report a continuity indicator for the top-200 series covering at least 24 of the last 26 months.
- **REQ-10** (CAP-1): Farmer-facing reads shall read the canonical price store and never the legacy price table.
- **REQ-11** (CAP-1): The accuracy summary shall report ingestion freshness and evaluated-forecast count from the live canonical store.
- **REQ-12** (CAP-2): The platform shall link each commodity to its group, variety, grade, storability class, and maximum eligible horizon.
- **REQ-13** (CAP-2): The platform shall link each mandi to its district, state, and coordinates where known, and flag mandis without coordinates.
- **REQ-14** (CAP-2): The feature store shall expose calendar, crop-season, festival, and gap-age signals anchored to the forecast origin date.
- **REQ-15** (CAP-2): The platform shall record an arrivals-presence flag and never replace a missing arrival quantity with zero.
- **REQ-16** (CAP-2): The platform shall expose MSP floor and price-to-MSP ratio features indexed by effective marketing season.
- **REQ-17** (CAP-2): The platform shall expose district rainfall and temperature series, with cumulative seasonal anomalies, dated on or before the origin date.
- **REQ-18** (CAP-2): The platform shall expose futures and forward-curve features where available and a missingness indicator where absent.
- **REQ-19** (CAP-2): IF a feature carries a source date later than the origin date, THEN the build shall fail and name that feature.
- **REQ-20** (CAP-3): The platform shall produce price forecasts at 7, 14, 30, 60, 90, 120, and 180 day horizons.
- **REQ-21** (CAP-3): Each horizon shall use a model trained directly on that horizon, never a daily model rolled forward.
- **REQ-22** (CAP-3): The platform shall benchmark naive and seasonal-naive baselines against every candidate model on identical walk-forward splits.
- **REQ-23** (CAP-3): The platform shall publish P10, P50, and P90 price quantiles for every served entity and horizon.
- **REQ-24** (CAP-3): The platform shall reconcile entity forecasts across commodity, state, district, and mandi levels.
- **REQ-25** (CAP-3): The champion for each entity and horizon shall be the lowest-error candidate on out-of-time walk-forward validation.
- **REQ-26** (CAP-3): IF no candidate model beats the naive baseline, THEN the platform shall serve the baseline as champion.
- **REQ-27** (CAP-4): The platform shall cap advisory forecasts at 180 days and reject any longer request.
- **REQ-28** (CAP-4): The platform shall refuse horizons longer than 30 days for commodities whose historical error exceeds their perishable ceiling.
- **REQ-29** (CAP-4): The platform shall apply a published accuracy floor per horizon and crop class to every served forecast.
- **REQ-30** (CAP-4): IF a served forecast misses its accuracy floor, THEN the platform shall mark it unsupported rather than serve it as supported.
- **REQ-31** (CAP-4): The governing project documents and service configuration shall state the 180-day cap and per-horizon floors as current policy.
- **REQ-32** (CAP-5): The forecast endpoint shall accept only the seven supported horizons and reject any other value with a structured error.
- **REQ-33** (CAP-5): Each forecast response shall state support status, point forecast, P10–P90 interval, champion model, data-as-of, exogenous coverage, and disclaimer.
- **REQ-34** (CAP-5): The liveness check shall answer without a database call, and readiness with one round trip.
- **REQ-35** (CAP-5): The administrative health response shall report ingestion freshness, gap counts, model freshness, exogenous freshness, and evaluation status within its latency budget.
- **REQ-36** (CAP-5): The accuracy summary shall break error, bias, and directional accuracy down by horizon, model family, and crop class, with baseline lift.
- **REQ-37** (CAP-5): The commodity listing shall report each commodity's storability class and maximum supported horizon.
- **REQ-38** (CAP-5): The platform shall expose seasonal and weather context for commodity, state, district, and mandi drill-downs.
- **REQ-39** (CAP-5): The dashboard shall offer 7-day, 30-day, 3-month, and 6-month horizon selection with P10–P90 bands and per-horizon accuracy.
- **REQ-40** (CAP-5): IF a horizon is unsupported for a commodity, THEN the dashboard shall state the reason and show no forecast.
- **REQ-41** (CAP-6): The test suite shall cover leakage, API contract, unit, and walk-forward backtest behaviour for every phase.
- **REQ-42** (CAP-6): The closeout report shall state dataset counts, a model-by-horizon benchmark table, verified endpoints, and remaining operational items.
- **REQ-43** (CAP-6): The datasets and session shall carry no test-debris rows and no orphaned background processes after verification.

## Invariants

- **INV-1 — Business key:** The tuple of state, district, market, arrival date, commodity, variety, and grade shall identify exactly one price row.
- **INV-2 — Leakage:** The platform shall exclude every feature, weather, seasonal, and exogenous value dated after the forecast origin date.
- **INV-3 — Null arrivals:** A missing arrival quantity shall remain NULL and never be stored, imputed, or aggregated as zero.
- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- **INV-5 — As-of honesty:** IF a forecast rests on data older than the current run, THEN the response shall carry its as-of date and stale flag.
- **INV-6 — Disclaimer:** IF a response carries a forecast or interval, THEN it shall carry the advisory disclaimer.
- **INV-7 — Secrets:** The platform shall read credentials from environment configuration and never print or commit them.
- **INV-8 — Debris:** IF a test or analysis creates rows or processes, THEN it shall remove them before the session ends.
- **INV-9 — Analytical scope:** IF a step is scoped for heavy analysis, THEN its memory and planner settings shall apply to that step only.

## Done when

- Every served horizon meets its accuracy floor and beats its naive baseline on the walk-forward benchmark, and the benchmark table covers 7, 30, 90 and 180 days for all six families (OKR-1, OKR-6, REQ-22).
- The data-quality mart, gap ledger and Phase 1/2 aggregates reconcile to the canonical store row count taken at run time, and continuity is reported over the top-200 series (OKR-3, OKR-4, REQ-08, REQ-09).
- All documented endpoints answer 200 inside their latency budgets against the dev database, and the API tests in `api-contract.md` §9 pass (OKR-5, REQ-32…REQ-40).
- A perishable at 90 days returns `unsupported_horizon_for_crop`, and no served forecast exceeds its crop class ceiling (REQ-28, REQ-30).
- Zero `ZZTest*` / `ZZFeatureDistrict*` rows remain and the closeout report carries counts, the benchmark and the endpoint table (REQ-42, REQ-43).

## Boundaries

- Non-goal: any change to settlement, the 0 % farmer commission, the 4–8 % platform margin, or payment logic (INV-4).
- Non-goal: TimescaleDB, Redis, MLflow, or any new cloud service (AGENTS.md §6.3).
- Non-goal: a 180-day daily-resolution rollout; long horizons are weekly and monthly panel outputs (REQ-21).
- Non-goal: populating `arrivals_tonnes`; the upstream feed carries no arrivals field.
- Non-goal: a dashboard redesign beyond horizon chips, uncertainty bands, refusal messaging and accuracy cards.
- Non-goal: guaranteeing a price, a return, or a trading signal in any response (INV-6).
- Touch point: `public.forecast_evaluations` and the legacy `public.mandi_prices` are Phase A surfaces, not new features.

## References

- Brief: `_bmad-output/initiative-fpi-multihorizon/brief-multihorizon-redesign.md`
- PRD: `_bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md`
- Horizon policy: `_bmad-output/initiative-fpi-multihorizon/horizon-policy.md`
- Model portfolio: `_bmad-output/initiative-fpi-multihorizon/model-portfolio.md`
- API contract: `_bmad-output/initiative-fpi-multihorizon/api-contract.md`

## Notes

- **Source conflict:** the brief calls migrations 019–022 pending; they are applied live (ledger holds 019–024, 2026-12-14). Phase A step 2 is already delivered.
- **Source conflict:** the brief reports `pct_error` / `direction_correct` NULL; migration 023 backfilled them (0 and 1 nulls of 559). REQ-01 and REQ-02 are regression guards.
- **Source conflict:** the brief reports ~18.70 % live MAPE; measured 19.46 % at 1–3 d and 17.37 % at 4–7 d, with no live row beyond 7 days.
- **Source conflict:** the brief's 4.73–9.62 % backtest range is correct as medians (1–3 / 4–7 / 8–14 d); maxima reach 13,088 %, so medians and means are reported separately (D5).
- **Source conflict:** the brief names `msp_prices` as the time-indexed series; the time-indexed table is `market_intel.msp_series`, while `public.msp_prices` is a 24-row snapshot (D3).
- **Source conflict:** the brief offers IMD or gridded weather; the implemented path is NASA POWER at state level, and `features.weather_daily` holds 0 rows pending write approval (D4).
- **Source conflict:** the brief asks to rebuild `calendar_gaps`; the table is empty today (PLAN §10 recorded 7,548,074 rows on 2026-12-11) and the rebuild is blocked on the standing write policy.
- **Source conflict:** the brief's continuity target (top-200 ≥ 24 of 26 months) is met by 0 of 200 series today; maximum coverage is 19 months.
- **Source conflict:** the brief's "dashboard if present" — it is present (`services/dashboard`), so REQ-39 and REQ-40 edit an existing surface.
- **Assumption:** the 14 d, 60 d and 120 d accuracy floors are interpolated between the brief's stated 7/30/90/180 floors and need confirmation (OQ-1).
- **Assumption:** the perishable error ceiling inside 30 days is 25 % walk-forward MAPE (OQ-2).
- **Assumption:** the latency budgets in `api-contract.md` §7 are proposed targets; the only ground truth is the `/admin/health` docstring recording "tens of seconds" today.
- **Assumption:** the minimum observation counts are 90 daily rows for horizons ≤ 30 d and 24 monthly rows for horizons ≥ 60 d.
- **Assumption:** the crop ceiling is read from `market_intel.commodity_group.max_horizon_days` (migration 024 seeds `spices_dry` at 90 days and `fibre` at 120); OQ-3 confirms whether the spice ceiling stands at 90 against the brief's shorter-cap phrasing.
- **Assumption:** state-level weather is acceptable for Phase B; district-gridded IMD data would need an account the project does not hold (OQ-4).
- **Source conflict:** the brief groups spices with perishables and implies a shorter cap; migration 024 seeds `spices_dry` at 90 days semi-storable and `fibre` at 120, so the ceiling comes from the group, not from the storability word.
- **Open question:** OQ-1 Good/Excellent bands; OQ-2 perishable error ceiling; OQ-3 spice class; OQ-4 weather grain; OQ-5 futures scope (NCDEX only or MCX agri too).
- **Note:** the test suite was not re-run for this document. The last recorded full run is 2026-12-14: 232 passed, 3 failed, 0 skipped, 573 s (PLAN.md §21). `test_phase_b.py:23-24` asserts the 30-day cap and will fail by design when Phase D raises it.
- **Decision (2026-12-14):** sliced into six epics adopted verbatim from the Capabilities table — CAP-1…CAP-6 → `epic-data-truth`, `epic-entity-signals`, `epic-horizon-engine`, `epic-horizon-policy`, `epic-api-contract`, `epic-verification` — in phase order A–F.
- **Decision (2026-12-14, stories):** every epic is now refined and sliced — 16 stories in total, CAP-1 → 4, CAP-2 → 3, CAP-3 → 3, CAP-4 → 2, CAP-5 → 3, CAP-6 → 1. Each epic's Requirements section carries its parent clauses verbatim, each story cites the parent REQ ids it owns, and REQ-01…REQ-43 are covered with no uncovered id and no unmapped OKR (`tickets.py trace`, 2026-12-14).
- **Decision (2026-12-14, stories) — the analyst's Phase C finding, answered:** the finding was that the seven-horizon build reaches 26 % of the store and its lifetime row-count gate cannot see the continuity defect. The answer is that the gate is not a lifetime count: `epic-horizon-engine` story 1 selects each horizon's evaluated entities by REQ-09's continuity bar and fails the build when a horizon's evaluated set falls below it, so a series with empty recent months is excluded by name instead of hidden in a favourable lifetime average.
- **Decision (2026-12-14):** D5's home is `epic-data-truth`'s diagnostic (median and mean reported separately); `epic-api-contract` consumes its published figures rather than rebuilding the convention.
- **Correction (2026-12-14):** an early draft of `epic-data-truth`'s Requirements paraphrased REQ-04–REQ-11 and gave INV-5 and INV-9 invented names. All six epics now quote the parent's clauses and invariants exactly; the corrected text is what the stories were sliced from.
