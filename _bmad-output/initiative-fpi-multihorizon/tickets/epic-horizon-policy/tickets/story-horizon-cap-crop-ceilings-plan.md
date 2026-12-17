---
title: 'A 180-day cap and crop-class ceilings that refuse with a reason'
type: feature
ticket: '1'
created: '2026-12-16'
status: built
baseline_revision: '7d2904d'
route: full
route_source: auto
risk: medium
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
context:
  - services/forecast/app/horizon_policy.py
  - services/forecast/app/main.py
  - services/forecast/tests/test_market_api.py
---

# A 180-day cap and crop-class ceilings that refuse with a reason

## Intent

**Traces:** REQ-27, REQ-28; INV-4

**Problem:** Every endpoint currently caps horizon requests at 30 days with FastAPI `Query(le=30)` (`/api/v1/market/forecast` `main.py:494`, `/api/v1/crop-view`, `/api/v1/forecasts`) and there is no per-commodity ceiling check: a storable cereal could never be asked for 180 days, a perishable above the error ceiling is never refused with a reason, and invalid horizons get FastAPI's generic validation detail instead of a named reason. Horizon-policy §1–§2 define the target: cap 180, supported horizons 7/14/30/60/90/120/180 (`horizons.SUPPORTED_HORIZONS`), per-commodity class ceilings already seeded in `market_intel.commodity_entity` (migration 024), and a perishable error ceiling of 25% MAPE (OQ-2 placeholder).

**Approach:** New shared module `services/forecast/app/horizon_policy.py` plus wiring into `/api/v1/market/forecast` only (the endpoint the story verify command targets; other endpoints move in Phase E):
- `MAX_HORIZON_DAYS = 180`, `SUPPORTED_HORIZONS = horizons.SUPPORTED_HORIZONS`, `PERISHABLE_CEILING_DAYS = 30`, `PERISHABLE_ERROR_CEILING_PCT = 25.0`.
- `classify(conn, commodity)` reads `market_intel.commodity_entity` by `commodity_name` → `(crop_class, storability, max_horizon_days)`; unresolved commodity → `("other", "perishable", 30)` fail-closed (horizon-policy §2).
- `measured_error(conn, commodity)` → MAPE % from `backtests.v_forecast_accuracy_by_commodity` for the commodity; `None` when the commodity has no evaluated forecasts (ceiling not shown exceeded — no error-based refusal).
- `evaluate(conn, commodity, horizon)` → `PolicyDecision(status, horizon_days, reason, max_supported_horizon_days, crop_class, ceiling, measured_error_pct)` with the order: (1) `horizon > 180` → invalid, reason names the 180-day cap and the supported set, never clamped; (2) horizon not in the supported set → invalid `INVALID_HORIZON` naming the supported set; (3) measured error > 25% and horizon > 30 → refused, reason names the 25% ceiling **and the measured error** (checked before the class ceiling so a perishable above the error ceiling names both numbers per REQ-28); (4) horizon > class `max_horizon_days` → refused, reason names the crop-class ceiling; (5) otherwise supported.
- Endpoint: `days` keeps `ge=1`, drops `le=30`; on `invalid` → `HTTPException(422, reason)` (existing `{"detail": ...}` style); on refusal → 200 JSON with `status: "unsupported_horizon_for_crop"`, `crop_class`, `max_supported_horizon_days`, `ceiling`, `measured_error_pct`, `reason`, `forecast: null` (a refused horizon is 200, not an error — api-contract §3); on supported → the existing `market.forecast_nearby` payload unchanged.

**Assumption (recorded, not silent):** "historical error" = `backtests.v_forecast_accuracy_by_commodity.mape` — the evaluated live forecast MAPE per commodity, the only populated error evidence in the permanent DB (checked 2026-12-16: 1,058 `public.forecast_evaluations` rows; walk-forward `backtests.baseline_metrics` has 0 rows until a benchmark run is persisted). When story 3.x benchmark runs are persisted, the source can switch to walk-forward MAPE without changing the decision shape.

## Boundaries & Constraints

**Always:**
- A refused horizon is served as 200 with `status: "unsupported_horizon_for_crop"`, `forecast: null` and a reason; never an empty forecast payload, never a forecast from a shorter horizon stretched to fill.
- >180 is rejected (422) naming the 180-day cap; no silent clamp anywhere.
- Unresolved commodity class falls back to `other` / `perishable` / 30 days — fail closed, never open.
- The refusal names numbers: ceiling value and the measured error that exceeded it (REQ-28), or the class ceiling in days.
- Decisions are pure functions of (commodity, horizon, DB rows) — no env toggles in this story.

**Never:**
- Never change `config.FPI_HORIZON_DAYS` (still 1–30 for the daily job), `/api/v1/crop-view`, `/api/v1/forecasts`, or docs that still say 30 — story 2 (REQ-31) updates config, governing docs and `test_phase_b.test_fpi_horizon_days_within_contract_cap` together; Phase E adopts the policy in the replaced contract endpoint.
- No dashboard change, no new tables, no writes to `public.*` or `market_intel.*`.
- Never refuse a supported horizon for a commodity whose measured error is within the ceiling (Wheat 13.8% at 60/180 stays served).

## I/O & Edge-Case Matrix

| ID | Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----|----------|--------------|---------------------------|----------------|
| REQ-27 | 180-day request served | storable within ceiling (Wheat, cereals max 180) | 200, existing forecast payload, no refusal status | — |
| REQ-27 | 181-day request refused | any commodity | 422, detail names the 180-day cap and supported set; no forecast value | 422 |
| REQ-27 | No silent clamp | `days=45` | 422 `INVALID_HORIZON` listing supported set (never served as 30) | 422 |
| REQ-28 | Perishable above error ceiling | Onion (vegetables, 33.35% > 25%) at 60 d | 200 refusal `unsupported_horizon_for_crop`, reason names ceiling 25% and measured error 33.35%, `max_supported_horizon_days=30`, `forecast: null` | — |
| REQ-28 | Perishable within ceiling at horizon ≤ 30 | Onion at 30 d | 200, existing payload (no refusal) | — |
| REQ-28 | Storable within ceiling | Wheat (13.82%) at 60 d | 200, existing payload | — |
| REQ-28 | Storable above error ceiling | Maize (cereals, 29.54% > 25%) at 60 d | 200 refusal naming ceiling 25% and measured error 29.54% | — |
| Class ceiling | Semi-storable above its class max | Chili Red (spices_dry, max 90) at 120 d | 200 refusal naming the 90-day crop-class ceiling | — |
| Fail closed | Unknown commodity name | commodity not in `commodity_entity` | class `other`, ceiling 30; >30 d refused | — |
| No evidence | Commodity with no evaluated forecasts | `measured_error = None` | no error-based refusal; class ceiling still applies | — |
| Regression | existing `test_horizon_validation` | days 0/31/45/-7 → 422, 30 → 200 | unchanged behaviour | — |

## Code Map

- `services/forecast/app/horizon_policy.py` — new: constants, `PolicyDecision`, `classify`, `measured_error`, `evaluate`, `refusal_body`.
- `services/forecast/app/main.py` — `/api/v1/market/forecast`: drop `le=30`, evaluate policy before `market.forecast_nearby`, map invalid → 422, refusal → 200 refusal body.
- `services/forecast/tests/test_market_api.py` — new tests under `MarketForecastTest` (`-k horizon`): cap served/refused, perishable error-ceiling refusal naming ceiling + error, storable within ceiling served at 60 d, class-ceiling refusal, no-clamp, fail-closed unknown commodity.
- `PLAN.md`, `README.md`, `AGENTS.md`, `horizon-policy.md` STATUS — story 4.1 status and evidence (Rule 15).

## Tasks & Acceptance

**Execution:**
- [x] `horizon_policy.py` — constants, classify, measured error, evaluate, refusal body.
- [x] `main.py` — wire `/api/v1/market/forecast` to the policy.
- [x] Tests in `test_market_api.py` (`-k horizon`) on the permanent DB (preflight §0).
- [x] Run suites, record results, update Rule 15 docs.

**Acceptance Criteria:**
- REQ-27: a 181-day request is refused with a named 180-day-cap reason and no forecast value; a 180-day request for a storable within-ceiling commodity is served; no request is silently clamped.
- REQ-28: a commodity whose measured error exceeds 25% is refused beyond 30 days with the ceiling and the measured error named; a storable within its ceiling is unaffected (served at 60 d).
- Verify command: `pytest services/forecast/tests/test_market_api.py -k horizon` passes against the permanent DB.

## Implementation Notes

- `services/forecast/app/horizon_policy.py`: `MAX_HORIZON_DAYS=180`; `SUPPORTED_HORIZONS` reuses `forecasting.horizons.SUPPORTED_HORIZONS`; `classify` reads `market_intel.commodity_entity` (unresolved/NULL ceiling → `("other", "perishable", 30)`); `measured_error` reads `backtests.v_forecast_accuracy_by_commodity.mape` ×100; `evaluate` checks cap → supported set → error ceiling (before class ceiling, so a perishable above 25% names the ceiling and measured error) → class ceiling → supported; `refusal_body` returns 200 JSON with `status`, `crop_class`, `max_supported_horizon_days`, `ceiling`, `measured_error_pct`, `reason`, `forecast: null`.
- `main.py` `/api/v1/market/forecast`: `days` keeps `ge=1` (0/-7 stay 422), drops `le=30`; invalid → `HTTPException(422, decision.reason)`; refused → 200 refusal body; supported → unchanged `market.forecast_nearby`.
- Verified 2026-12-16 on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`): `pytest tests/test_market_api.py -k horizon -q` → 8 passed, 16 deselected in 1.30s; `pytest tests/test_market_api.py -q` → 24 passed in 1.65s; `pytest tests/test_crop_view.py tests/test_phase_b.py -q` → 24 passed in 9.36s. Full `pytest tests` run was stopped by a 150 s timeout (long live-DB feature suites), not a failure.
- Live probe: Wheat 180 → 200 (scope `no_data`); Wheat 181 → 422 naming the 180-day cap; Onion 60 → 200 refused (33.35% > 25% ceiling, max 30); Wheat 60 → 200 served; Chili Red 120 → 200 refused (spices_dry 90-day ceiling); Marigold (Calcutta) 60 → 200 refused (class other, 30-day ceiling).

## Plan Change Log

- 2026-12-16 — drafted from story-horizon-cap-crop-ceilings.md + horizon-policy.md §1–§2 + api-contract §3; baseline 7d2904d.
- 2026-12-16 — built per plan; no plan deviations. Test file already had 1 `-k horizon` match (`test_horizon_validation`), so the verify command's 8 matches = 1 existing + 7 new tests.

## Code Review

### 2026-12-17

Review run: four lenses (blind-hunter, edge-case-hunter, verification-gap, intent-alignment) on the story 4.1 diff since baseline 7d2904d. All four lenses reported; none failed. Result: 1 decision-needed, 3 patch, 1 defer, 7 rejected.

- [x] [Review][Decision] 200 refusal body drops the response envelope the existing dashboard reads — a refused 200 for leafy/livestock commodities at days=30 lacks `scope`, `warnings`, `source_mandis`; `MarketForecastClient.jsx:392` then shows "No forecast is shown ... held-out accuracy is good enough" and never displays `reason`. Options: (1) dashboard renders `status === "unsupported_horizon_for_crop"` with `reason`, suppressing the accuracy copy; (2) `refusal_body` adds the standard envelope (`scope`, `warnings: [reason]`, `source_mandis: []`, `as_of`, `generated_at`, `origin`, `radius_km`); (3) both surfaces. Recommended: option 1 — fixes the farmer-visible harm without committing the new API response shape before story 4.2 aligns the contract. Resolved 2026-12-17: option 1 applied in `MarketForecastClient.jsx` (refusal branch shows `reason`; scope badge hidden when absent). [services/forecast/app/horizon_policy.py:152-164]
- [x] [Review][Patch] `PolicyDecision.max_supported_horizon_days` overstates the supported maximum when the error ceiling applies — Maize at 30 d reports 180 though 60 d is refused; effective max = min(class_max, 30) when error > 25, else min(class_max, 180). Applied 2026-12-17 in `horizon_policy.evaluate` (reason, refusal max and supported max all use `effective_max`). [services/forecast/app/horizon_policy.py:114-154]
- [x] [Review][Patch] Untested horizon-policy branches: no error evidence (`measured_error` None, e.g. Spinach), error == 25.0 boundary, and a sub-30-day crop-class ceiling at a supported horizon ≤ 30 (leafy/livestock 14 d at days=30). Applied 2026-12-17: `test_no_error_evidence_uses_class_ceiling_only` and `test_error_ceiling_boundary_is_strict`. [services/forecast/tests/test_market_api.py:475-510]
- [x] [Review][Patch] 422 body shape for days 31–180 (string detail naming `INVALID_HORIZON`) is not pinned; the existing test asserts only status 422 for 31/45 while 0/-7 keep FastAPI's list detail. Applied 2026-12-17: `test_policy_invalid_horizon_returns_string_detail`. [services/forecast/tests/test_market_api.py:512-521]
- [x] [Review][Defer] `classify()` assumes `commodity_name` is unique in `commodity_entity` (no unique constraint; 0 duplicates in 368 rows checked 2026-12-17) — deferred, see deferred-work.md. [services/forecast/app/horizon_policy.py:60-72]

**Rejected (7):** R5 (low) live-DB pinned MAPE values — repo test convention, drift fails loudly; R6 (low) 422 detail shape change for days 31–180 — invisible to consumers, revert adds complexity; R7 (low) success payload has no `status` — cosmetic, no reader; R9 (low) two extra lookup queries per supported request — not a defect; R13 (false) `days` has no Query upper bound — the policy rejects > 180 with 422, no crash path; R18 (low) error source is live-forecast MAPE vs OQ-2 walk-forward — documented substitution (walk-forward `baseline_metrics` empty), refusal names ceiling and error; R19 (false) literal "≤ 180 shall be served" vs supported-set 422 — supported-set reading confirmed by no-silent-clamp, plan acceptance and `test_horizon_validation`.

Applied 2026-12-17: dashboard refusal branch in `MarketForecastClient.jsx`; effective max in `horizon_policy.evaluate`; three tests in `test_market_api.py`. Verified: `pytest tests/test_market_api.py -q` → 27 passed; `next build` in `services/dashboard` clean.
