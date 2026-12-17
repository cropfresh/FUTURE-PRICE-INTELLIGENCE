# Horizon policy and calibrated gates

**STATUS:** APPROVED - implemented (story 4.1 only; floors, config and doc alignment remain story 4.2)
**LAST UPDATED:** 2026-12-16
**STATUS EVIDENCE:** 2026-12-16 — story 4.1 landed: `services/forecast/app/horizon_policy.py` (180-day cap, supported horizons, crop-class ceilings from `market_intel.commodity_entity`, 25% perishable error ceiling from `backtests.v_forecast_accuracy_by_commodity`) wired into `GET /api/v1/market/forecast`; `pytest services/forecast/tests/test_market_api.py -k horizon -q` → 8 passed (16 deselected). `config.FPI_HORIZON_DAYS` (1–30), `/api/v1/crop-view`, `/api/v1/forecasts` and `test_phase_b.py:23-24` unchanged — story 4.2.

Companion to `initiative-fpi-multihorizon.md` (REQ-20…REQ-31, OKR-1).

## 1. Supported horizons

| Horizon | Resolution of the served value | Origin feature block | Evaluation status today |
| --- | --- | --- | --- |
| 7 d | daily | daily-origin lags, calendar, weather | live rows exist (1–7 d buckets) |
| 14 d | daily | daily-origin lags, calendar, weather | live rows exist (8–14 d bucket empty) |
| 30 d | daily | daily-origin plus weekly panel | no live rows |
| 60 d | weekly panel | commodity × state/district weekly | no live rows |
| 90 d | weekly panel | commodity × state/district weekly + seasonal | no live rows |
| 120 d | monthly panel | commodity × state/district monthly | no live rows |
| 180 d | monthly panel | commodity × state/district monthly + seasonal | no live rows |

Served values at 60 d and beyond are weekly and monthly panel forecasts, never a 180-step daily rollout (REQ-21). A request for any other horizon is rejected with a structured error (REQ-32); it is never clamped to the nearest supported value.

## 2. Crop classes and eligible horizon

| Group (`commodity_group`) | Storability | Ceiling (`max_horizon_days`) | Members (examples) | Rationale |
| --- | --- | --- | --- | --- |
| cereals | storable | 180 | paddy, wheat, maize, jowar, bajra | Warehouse-holdable across a season |
| pulses | storable | 180 | gram, arhar, urad, moong | Dry, holdable, MSP-anchored |
| oilseeds | storable | 180 | groundnut, mustard, soyabean, copra | Oil content stable over months |
| tree_fruits | storable | 180 | arecanut, cashew, coconut | Harvested in windows, sold across the year |
| fibre | storable | 120 | cotton, jute | Ginnable and stored, four-month horizon |
| spices_dry | semi_storable | 90 | dry chilli, turmeric, coriander | Storable but price-volatile |
| pulses_green | perishable | 30 | green pea, beans | Short shelf life |
| vegetables | perishable | 30 | tomato, onion, potato, brinjal | High volatility, 30-day advisory ceiling |
| leafy_vegetables | highly_perishable | 14 | spinach, coriander leaf | One to two week shelf life |
| fruits_fresh | perishable | 30 | banana, mango, apple, grapes | Ripening window caps the horizon |
| livestock_fishery | highly_perishable | 14 | fish, egg, poultry | Daily clearance, no storage |
| other | perishable | 30 | unclassified | Conservative until classified |

These twelve rows are the seed already applied by `db/migrations/024_entity_exogenous.up.sql` (lines 37–64) into `market_intel.commodity_group`, and `market_intel.commodity_entity` carries the resolved `storability` and `max_horizon_days` per commodity. The ceiling comes from the group, not from the storability word: `fibre` is storable and still stops at 120 days. A commodity whose group is unresolved falls to `other` (30 days, fail-closed, REQ-28).

This corrects the brief, which groups spices with perishables and implies a shorter cap: the implemented ceiling for `spices_dry` is 90 days. OQ-3 asks whether 90 days stands or the ceiling drops to 30.

## 3. Accuracy floors

| Horizon | storable (≤ 180) | semi_storable (≤ 90) | perishable (≤ 30) | highly_perishable (≤ 14) |
| --- | --- | --- | --- | --- |
| 7 d | ≤ 10 % | ≤ 10 % | ≤ 10 % | ≤ 10 % |
| 14 d | ≤ 11 % | ≤ 11 % | ≤ 11 % | ≤ 11 % |
| 30 d | ≤ 12 % | ≤ 12 % | ≤ 12 % | not served |
| 60 d | ≤ 13 % | ≤ 13 % | not served | not served |
| 90 d | ≤ 15 % | ≤ 15 % | not served | not served |
| 120 d | ≤ 16 % | not served | not served | not served |
| 180 d | ≤ 18 % | not served | not served | not served |

All values are MAPE on walk-forward splits. "Not served" means the group's `max_horizon_days` refuses the request before a floor is consulted; the two gates are independent, and a horizon inside a group's ceiling still has to meet its floor.

The 7 d, 30 d, 90 d and 180 d floors are the brief's numbers verbatim. The 14 d, 60 d and 120 d floors are interpolated between them and recorded as an Assumption in the container; OQ-1 confirms them.

A floor is necessary and not sufficient: a forecast is served as `supported` only when its champion also beats the naive baseline for the same entity and horizon (REQ-25, REQ-26). Meeting the floor while losing to naive means the baseline is served instead.

## 4. Gate logic

```
request(commodity, location, horizon)
  if horizon not in [7,14,30,60,90,120,180]        -> 422 INVALID_HORIZON
  if horizon > max_horizon(class(commodity))       -> status unsupported_horizon_for_crop
  if history(series) < min_observations(class,horizon)
                                                   -> status insufficient_history
  if champion_error(series,horizon) > floor(horizon,class)
                                                   -> status unsupported_horizon_for_crop
  else                                             -> status supported
```

`min_observations` is 90 daily observations for horizons ≤ 30 d and 24 monthly observations for horizons ≥ 60 d. Both values are Assumptions; the 24-month figure matches the continuity SLI in REQ-09.

The gate is advisory in both directions: a refused horizon returns the reason and the last supported horizon for that commodity, never a forecast with a caveat dressed up as a supported one.

## 5. Refusal for perishables beyond 30 days

A perishable request at 60, 90, 120 or 180 days returns `unsupported_horizon_for_crop` with the perishable ceiling and the current measured error in the response details. The dashboard shows the same message and offers the 30-day alternative (REQ-40).

OQ-2 asks for the error ceiling that would additionally block a perishable inside its own 30-day window. The proposed placeholder — refuse when walk-forward MAPE exceeds 25 % for the commodity — is recorded as an Assumption and must be confirmed before Phase D ships.

## 6. Spec artifacts that change together (REQ-31)

| Artifact | Current value | Target value |
| --- | --- | --- |
| `AGENTS.md` §6 rule 6 | 30-day horizon cap, JSON payload cap | 180-day cap, per-horizon floors, perishable refusal rule |
| `services/forecast/app/config.py` | `FPI_HORIZON_DAYS` 1–30 | 1–180 with the supported set as an explicit list |
| `services/forecast/scripts/backtest_horizons.py` | 1–14 d buckets | 7/14/30/60/90/120/180 d |
| `services/forecast/tests/test_phase_b.py` | asserts `FPI_HORIZON_DAYS <= 30` | asserts the seven supported horizons and the gate statuses |
| `docs/market-intelligence/04-API-CONTRACT.md` | horizon-agnostic forecast shape | the shape in `api-contract.md` |

`test_phase_b.py` currently fails any change that raises the cap. That assertion is the guard the brief asks to replace deliberately, so Phase D edits the test with its new expectation and records the change in `PLAN.md` — it is not a passing test to route around.

## 7. Backward compatibility

Existing stored forecasts carry `horizon_days` 1–7 and their `model` values (`seasonal_naive`, `holt_winters`, `ensemble`). The new contract adds horizons and champion names without renaming existing values, so `/api/v1/accuracy/summary` can report old and new rows in one table split by horizon bucket. Legacy rows never gain a `supported` status at horizons they were not trained for.
