# PRD — Multi-horizon Future Price Intelligence (FPI)

**STATUS:** APPROVED (documents only) — contract recorded; no implementation started by this document.
**LAST UPDATED:** 2026-12-14
**STATUS EVIDENCE:** 2026-12-14 — baseline in §5 measured read-only on `127.0.0.1:5433/market_intel` (PostgreSQL 18.7): `market_intel.mandi_prices` 28,346,419 rows; `public.forecast_evaluations` 559 rows with 0 null `pct_error`; `features.weather_daily` 0 rows; `market_intel.calendar_gaps` 0 rows; top-200 series continuity 0/200. Requirements REQ-01…REQ-43 live in `initiative-fpi-multihorizon.md`.

## 1. Purpose

CropFresh advises farmers on where and when to sell. Today the platform forecasts seven days ahead from a small set of statistical models, and the advisory stops at 30 days. A farmer deciding whether to hold a harvest, and an analyst reviewing a mandi's seasonal position, both need the same answer at a longer range: what is this price likely to be, how wide is the uncertainty, and how good has this platform been at that horizon.

This PRD turns the pasted redesign brief (`brief-multihorizon-redesign.md`) into an executable product contract. The brief was written against an older picture of the repository; §5 and §9 correct it against what the database and code actually contain on 2026-12-14. Where the brief and the repository disagree, this PRD states the measured position and keeps the brief's intent.

## 2. Who this is for

| User | Job to be done | What breaks today |
| --- | --- | --- |
| Farmer deciding a sale window | "If I wait a month, is the price likely to be better, and how sure are you?" | No forecast beyond 30 days; no calibrated uncertainty band in the advisory path |
| District/mandi analyst | "Is this mandi's price out of line with its state and commodity?" | No reconciled hierarchy, no seasonal or weather context for a drill-down |
| FPI operator | "Is the data current, is the model honest, and did last night's run work?" | Freshness and evaluation signals exist but the data mart is out of sync with the store |
| Platform reviewer | "Prove the accuracy claim at this horizon" | Live error and backtest error are reported on different horizons and different series sets |

## 3. Outcome

When this initiative completes, a farmer or analyst can request an advisory price forecast at 7, 14, 30, 60, 90, 120, or 180 days for an eligible commodity and location, receive a P10–P90 band and the named champion model behind the point forecast, and see per-horizon accuracy that was measured on the same walk-forward splits for every model family — with perishables explicitly refused beyond their safe horizon instead of silently forecast.

## 4. Scope

In scope: the six phases of the brief (data repair and live error audit, entity and exogenous signals, the multi-horizon engine, horizon policy, the API and dashboard contract, verification and closeout), executed in that order.

Out of scope: settlement, the 0 % farmer commission, the 4–8 % platform margin, payment logic, and any change that would let a forecast alter a transaction. Also out of scope: TimescaleDB, Redis, MLflow, new cloud services, a 180-day daily-resolution rollout, and populating `arrivals_tonnes` (the feed carries no arrivals field).

## 5. Current state (measured 2026-12-14)

The brief's picture of the repository is partly stale. This table is the baseline the requirements are written against.

| Area | Brief said | Measured today | Consequence |
| --- | --- | --- | --- |
| Canonical price store | 28.34M+ rows | `market_intel.mandi_prices` = 28,346,419 rows, 2020-01-01 … 2026-12-14 | Phase A reconciles the marts to this number, not a fixed one |
| Legacy store | read paths may use it | `public.mandi_prices` = 8,788,694 rows, still present | REQ-10 forbids farmer-facing reads against it |
| K2 migrations 019–022 | pending | applied live 2026-12-14; ledger holds 019–024 | Phase A step 2 is already delivered; the reslice should not rebuild it |
| Evaluation columns | `pct_error`, `direction_correct` NULL | 559 rows; 0 null `pct_error`, 1 null `direction_correct` | REQ-01/REQ-02 reduce to a regression guard plus backfill coverage |
| Live error | ~18.70 % MAPE | 19.46 % at 1–3 d (356 evals), 17.37 % at 4–7 d (203), 19.0 % pooled; bias −7 %; directional accuracy 48.5 % / 52.7 % | Live error is roughly double the backtest bucket and directional accuracy is a coin flip |
| Backtest error | 4.73 %–9.62 % | median MAPE 4.73 / 6.50 / 9.62 % for 1–3 / 4–7 / 8–14 d; maxima to 13,088 % | Medians are honest; means are polluted by near-zero-price series |
| Live horizons | not stated | no live evaluation beyond 7 days; buckets 1–3 and 4–7 only | The 8–14 d and 30 d+ accuracy claims have no live evidence yet |
| Champion models | GBDT families available | holt_winters 3,433 / seasonal_naive 1,886 / moving_avg 1,795 / ensemble 1,439 across 8,553 horizon pairs; LightGBM wins 119 of 1,054 entity pairs | No GBDT champion at any horizon bucket today |
| GBDT dependencies | — | lightgbm, xgboost, catboost, statsmodels importable in `services/forecast/.venv` | Phase C needs modelling work, not installation |
| Data-quality mart | rebuild to match store | 128,139 series summing to 28,331,822 rows — 14,597 below the store | REQ-08 has a measured, growing delta |
| Gap ledgers | rebuild `calendar_gaps` | `calendar_gaps` = 0 rows, `known_upstream_gaps` = 0 rows (PLAN §10 recorded 7,548,074 and 2 on 2026-12-11) | The ledger is empty today; the rebuild is blocked on write approval |
| Continuity SLI | top-200 ≥ 24 of 26 months | 0 of 200 series reach 24 months; maximum 19 | The SLI cannot pass until the archive backfill runs |
| Monthly coverage 2026 | 04-22 … 11-25 hole | Jan 192k, Feb 152k, Mar 121k, Apr 167k, Jul 22k, Nov 15k, Dec 55k; May, Jun, Aug, Sep, Oct = 0 | Five whole months absent, two partial |
| Weather | IMD/gridded district or state | `features.weather_daily` = 0 rows; migration 024 defines it at state level from NASA POWER | IMD gridded archives need a registered account; the implemented source is NASA POWER |
| MSP | `msp_prices` time-indexed | `public.msp_prices` 24 rows (snapshot); `market_intel.msp_series` 24 rows (time-indexed) | Phase B extends `msp_series`, and leaves the snapshot read-only |
| Futures | where available | `public.futures_prices` 112 rows, `features.futures_daily` 112 rows | Coverage is thin; missingness indicators are the honest answer |
| Horizon cap | 30 days | `FPI_HORIZON_DAYS` ≤ 30, `/api/v1/forecasts` `le=30`, `test_phase_b.py` asserts ≤ 30 | Phase D is a deliberate, documented spec change, not a bug fix |
| Crop ceilings | not stated | migration 024 seeds 12 groups into `market_intel.commodity_group`: cereals/pulses/oilseeds/tree_fruits 180, fibre 120, spices_dry 90, perishable groups 30, leafy and livestock 14 | The ceiling is already data, not policy prose; Phase D reads it and Phase C must not exceed it |
| Service state | — | API not running on this host at measurement time (nothing on port 8000) | Latency results in Phase F are first measurements, not regressions |
| Test suite | — | last recorded full run 2026-12-14: 232 passed, 3 failed, 0 skipped, 573 s | The run is the Phase F baseline; it was not re-run for this document |

## 6. What each phase delivers

Each phase's requirements are numbered in `initiative-fpi-multihorizon.md`; this section states the product intent and the acceptance evidence.

### Phase A — Data truth and ingestion continuity (CAP-1, REQ-01…REQ-11)

The point of Phase A is that every later accuracy claim rests on data that reconciles and an evaluation that is computed, not inherited. Two things must become true: the scored-forecast record carries error, bias, direction and horizon bucket for every row; and the marts (`commodity_mandi_data_quality`, `calendar_gaps`, Phase 1/2 aggregates) sum to the canonical store exactly.

Acceptance: a diagnostic script reproduces the live-versus-backtest divergence and names its cause from measured numbers — the current evidence points at three compounding causes, and the script must separate them: (a) different series sets, because backtests score every series with history while live scoring covers only the pairs the daily job selected; (b) different horizons, because 19 % is measured only at 1–7 days where the daily job forecasts, while the 9.62 % bucket is 8–14 days; (c) degenerate series, where an actual price near zero inflates a percentage error to the 13,088 % seen in the backtest maxima, so medians and means must be reported separately.

The continuity SLI is reported daily over the top-200 series; its pass condition (24 of the last 26 months) is unreachable until the archive backfill of May, June, August, September and October 2026 lands, which is why REQ-07 separates verified upstream gaps from ingestion gaps before REQ-09 can be scored.

### Phase B — Entity hierarchy and leakage-safe signals (CAP-2, REQ-12…REQ-19)

Product dimensions (group → commodity → variety → grade, each with a storability class and a maximum eligible horizon) and geography (state → district → mandi → coordinates) become first-class links rather than repeated strings. Every signal — calendar, crop season, festival demand, gap age, MSP floor ratio, rainfall and temperature anomaly, futures — is anchored to the origin date and fails the build if it carries a later source date.

Acceptance: the leakage check is a failing build, not a warning (REQ-19); `arrivals_tonnes` stays NULL and presence is carried as its own flag (REQ-15, INV-3).

### Phase C — Multi-horizon engine (CAP-3, REQ-20…REQ-26)

Seven horizons, each served by a model trained directly on that horizon. Short horizons use daily-origin features; 60–180 days use commodity × state/district monthly and weekly panel features. Every candidate family is scored on identical walk-forward splits against both naive baselines, and a champion is chosen per entity and horizon with the baseline retained whenever the ML candidate does not beat it. Model families, feature blocks, the benchmark protocol and the reconciliation order are specified in `model-portfolio.md`.

Acceptance: a benchmark table exists for 7, 30, 90 and 180 days with the same folds for every family, and no served pair lacks a recorded champion (OKR-6).

### Phase D — Horizon policy and calibrated gates (CAP-4, REQ-27…REQ-31)

The flat 12 % gate and the 30-day cap are replaced by per-horizon, per-crop-class floors and a 180-day maximum. `horizon-policy.md` carries the numbers and the gate logic; `AGENTS.md` §6, `config.py`, `backtest_horizons.py` and `test_phase_b.py` change together as one documented spec upgrade (REQ-31).

Acceptance: a perishable request at 90 days returns `unsupported_horizon_for_crop`, and a storable cereal at 180 days is served only if the walk-forward error is within the 180-day floor and below its naive baseline.

### Phase E — API and dashboard contract (CAP-5, REQ-32…REQ-40)

The forecast endpoint accepts the seven horizons and answers with support status, P50 point, P10–P90 interval, champion model, data-as-of date, exogenous coverage and the advisory disclaimer. Accuracy is reported by horizon, model family and crop class with baseline lift. Health endpoints keep their separate jobs: liveness without the database, readiness with one round trip, and an administrative summary that reports freshness and gap counts within its budget. `api-contract.md` holds the shapes, status codes, error envelope and the dashboard contract.

Acceptance: each documented example in `api-contract.md` is exercised by an API test against the real database, and an unsupported horizon returns the documented status rather than a 500 or a silently clamped number.

### Phase F — Verification and closeout (CAP-6, REQ-41…REQ-43)

Leakage, API-contract, unit and walk-forward checks run for every phase; debris and background processes are cleared; the closeout report carries the dataset counts, the model-by-horizon benchmark and the status of each documented endpoint.

## 7. Risks

| Risk | Trigger | Mitigation |
| --- | --- | --- |
| Archive backfill never lands | Write approval withheld | Portions B and C proceed on the 2026-07/11/12 data; the continuity SLI is reported as failing, never suppressed (INV-5) |
| Long horizons are unverifiable | No live evaluation beyond 7 days before Phase C | Champion selection is walk-forward only; long-horizon accuracy is labelled backtest-derived until live rows exist |
| Degenerate series dominate error | Actual price near zero | Medians and means reported separately; a minimum-price floor for scoring is a Phase C decision, not a Phase A one |
| Weather never populated | NASA POWER fetch unapproved | `exogenous_coverage` reports the gap; the model degrades to calendar-only features with the missingness flag set |
| Spec drift between docs and config | Phase D edits one artifact only | REQ-31 requires all five artifacts in one change; the closeout report cites each |
| Rebuild makes the store inconsistent | Mart rebuild runs while ingestion continues | Rebuild in one transaction per logical step with the store count captured at start, and re-verify the delta |

## 8. Decisions taken in this document

- **D1** — The initiative is sliced by the brief's six phases, because each phase has a different verification gate and Phase A blocks the accuracy claims of every later phase.
- **D2** — The measured 2026-12-14 baseline replaces the brief's stale figures wherever they differ, and each difference is recorded in §5 and in the container's Notes.
- **D3** — `market_intel.msp_series` is the MSP source of record; `public.msp_prices` stays as a read-only 24-row snapshot.
- **D4** — NASA POWER at state level is the weather source of record for Phase B, because IMD gridded archives require a registered account the project does not hold.
- **D5** — Median and mean error are reported separately for every accuracy figure, because the 13,088 % backtest maximum makes a mean alone misleading.
- **D6** — The 180-day cap and per-horizon floors are a deliberate policy upgrade recorded in `horizon-policy.md`, and `AGENTS.md` §6 must be edited in the same change.

## 9. Source conflicts (brief versus repository, 2026-12-14)

Each conflict is resolved in favour of the measured state, with the brief's intent preserved.

1. **K2 migrations "pending"** — they are applied live; a reslice must not recreate them.
2. **Evaluation columns "NULL"** — backfilled by migration 023; the requirement becomes a regression guard.
3. **"~18.70 % MAPE"** — measured 19.46 % at 1–3 d and 17.37 % at 4–7 d, pooled 19.0 %, all inside 7 days.
4. **"4.73 %–9.62 % backtest buckets"** — correct as medians for 1–3/4–7/8–14 d; maxima reach 13,088 %, so the comparison must be median-to-median.
5. **"`msp_prices` time-indexed"** — the time-indexed table is `market_intel.msp_series`; `public.msp_prices` is a snapshot.
6. **"IMD/gridded district or state rainfall"** — the implemented path is NASA POWER at state level; the district-gridded option is not available without an IMD account.
7. **"28.34M+ rows"** — 28,346,419 today; any reconciliation check takes the count at run time.
8. **"`evaluated_forecasts = 0`"** — 559 evaluations exist in the 14-day window; the read path and freshness source still need the audit in REQ-11.
9. **"rebuild `calendar_gaps`"** — the table is empty today although PLAN §10 recorded 7,548,074 rows on 2026-12-11; the rebuild is blocked on the standing write policy.
10. **"top-200 series with ≥ 24 of the last 26 months"** — 0 of 200 qualify today; the SLI is reported as failing until the backfill lands.
11. **"12 % flat gate and 30-day cap"** — confirmed in code and in `test_phase_b.py`; Phase D is a real behaviour change that needs the test updated deliberately.
12. **"Dashboard if present"** — it is present (`services/dashboard`, with accuracy, crop-view and futures pages); the horizon selector is an edit to an existing surface, not a new app.
13. **"spices … capped at shorter horizons"** — migration 024 already seeds `spices_dry` at 90 days (semi-storable) and `fibre` at 120; the ceiling is per commodity group, so the policy in `horizon-policy.md` uses the implemented seed and OQ-3 asks whether the spice ceiling drops to 30.

## 10. Open questions

- OQ-1 — What are the Good and Excellent bands above the stated accuracy floors (OKR-1)? The brief gives one floor per horizon only.
- OQ-2 — What error ceiling blocks horizons beyond 30 days for a perishable? The brief says "historical error exceeds safe advisory thresholds" without a number; `horizon-policy.md` proposes a placeholder that needs confirmation.
- OQ-3 — Do spices (cardamom, chilli) follow the perishable 30-day cap or a separate class? The brief lists them with perishables but their storability differs.
- OQ-4 — Is state-level weather acceptable for Phase B, or is district-gridded IMD data a hard requirement that should block the phase?
- OQ-5 — Which futures exchanges count as available price discovery — NCDEX only (112 rows today) or MCX agri contracts too?

## 11. References

- Brief: `brief-multihorizon-redesign.md`
- Requirements contract: `initiative-fpi-multihorizon.md`
- Horizon policy and gates: `horizon-policy.md`
- Model portfolio and benchmark protocol: `model-portfolio.md`
- API and dashboard contract: `api-contract.md`
- Project status: `PLAN.md` §19–§21
- Platform rules: `AGENTS.md` §6
