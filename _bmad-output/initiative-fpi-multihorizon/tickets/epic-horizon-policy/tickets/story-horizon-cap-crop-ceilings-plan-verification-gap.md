Read the reviewer instructions inlined below completely and follow it as your review instructions.
````markdown
# Verification Gap Review

**Goal:** Find behavior this change altered that could break later without any test failing. Do not hunt for bugs; report the ones you run into while tracing.

A gap finding is a request to add or change one test. File it only when you can name a specific regression that test would catch. If no such test is worth writing, there is nothing to file.

Gap shapes:

1. **Regression gap:** the changed code could regress where it is used, and no test would fail.
2. **Missing-adoption gap:** a site that should use the new behavior still handles the case its own way, and no test would catch that.
3. **Broken-verification gap:** a test looks like it covers the change but does not: it is skipped, flaky, not run normally, or too weak to see the regression.
4. **Stale-verification gap:** a test this change made wrong or moot. It may still pass.

## Evidence rules

- Read a test before saying what it covers or misses.
- Before saying no test exists, search the repo for the symbol under test and its imports. Expected file locations are not enough.
- Say what you checked and how far you looked. Drop any finding you cannot ground.
- Do not assign severity, confidence, priority, or ranking.

## Sequence

### Step 1: Screen

Take each part of the change separately. Skip a part that changes no behavior: no change to return values, thrown errors, side effects callers can see, or observable state (including iteration order and emitted messages). Formatting, comments, renames, trivial getters and pass-throughs, and type-only changes are examples. Once a part is skipped, do not look at its callers or tests.

Also skip parts that are not worth a test: static text such as prompts, skills, and documents; LLM output; and build, toolchain, dependency, and configuration changes that the build or CI run itself checks.

Do not skip test-only parts. A deleted or weakened test is checked in Step 4; every touched test is read in Step 5.

If every part is skipped, output the clean result.

### Step 2: Name the changed behavior

For each remaining part, say what behavior differs from before: output, side effect, branch, error path, schema or event shape, default, validation rule, external contract. Handle each behavior separately.

### Step 3: Find where it is used

Trace each changed behavior to the code that observes it: direct callers, registered entry points (routes, commands, DI), and contract consumers (schemas, events, APIs, database readers).

Stop a path when a test there would catch a regression, when the consumer does not observe the change, or when the next hop is a guess (dynamic dispatch, reflection, code outside the repo). One to three hops is usually enough. With more than five similar consumers, check representative ones and expand only when a consumer uses the behavior differently.

### Step 4: Name the regression, then check the test

When `Traced intent:` is provided and cites requirement, invariant, or measurement IDs (`REQ`, `CAP`, `INV`, `OKR`, or legacy `R<n>` / `FR` / Given/When/Then criteria), verify each changed behavior or measurement check has a test observing its outcome. Report an uncovered traced ID whose changed behavior could regress silently as a regression gap citing that ID.

For each consumer, name the smallest realistic regression it would see: the branch inverted, the default dropped, the field omitted, the old error code returned, the integration call skipped. This is the Demonstration. It describes what goes wrong for the consumer. "This line could be removed without a test failing" is not a regression. If there is no regression (the state is unreachable, the branch is defensive, the code repeats what another line already guarantees), drop the path. There is no finding and nowhere else to file it.

A missing-adoption gap needs two things: evidence the change means the new behavior to replace the local one (PR intent, naming or docs, a replaced sibling site, deleted duplicate logic, a test defining the new rule), and the same observable contract at both sites. Without both, it is a refactor suggestion, not a finding. With both, missing coverage of the non-adoption is the gap.

Read the relevant test. Would the Demonstration make an assertion fail?

- Yes: the behavior is verified. No finding.
- No test runs the path, or the test is skipped, flaky, or not run normally, or it runs the code without checking the changed result: report a regression gap or broken-verification gap.
- No test asserts the site adopts the new behavior: report a missing-adoption gap.

A test counts only when it runs normally and an assertion observes the changed output, branch, or contract. These do not count: assertions on source text; success, no-throw, or snapshot-only checks; mock or log-call checks; manual checks; tests that mock away the integration; end-to-end tests that pass through without checking the changed output; stale assertions or fixtures. For example, `expect(x ?? DEFAULT).toBe(DEFAULT)` passes when `x` is missing.

Common patterns: a helper test covers the branch but caller values skip it; a payload or schema change is not checked at the consumer; migration tests only create new-format rows; a handled partial-failure path has no test; a deleted or weakened test leaves behavior unpinned (deleting a source-text assertion is not this).

### Step 5: Check the touched tests

A test is wrong when what it asserts is not what the code should do after this change. A test or test comment is moot when it no longer exercises or describes anything. Report either as a stale-verification gap, saying what the test should assert instead, or that it should go.

### Step 6: Confirm

Before writing a finding, re-open the tests or search results it relies on. Check that the Demonstration names a regression and no test you read would catch it, or that the stale assertion pins the outcome you say it does. Explain why the test misses the regression from what it sets up and checks.

Do not report: cases the compiler or type checker enforces; behavior an integration, contract, or end-to-end test already verifies; low coverage or a missing test file by itself; untested code the change did not touch.

Defects you ran into while tracing go under `Other findings`. Do not go looking for more.

## Output format

One block per gap. No general advice, no severity or confidence. Triage trusts a gap finding as filed and does not re-verify it, so each block must stand on its own evidence.

```markdown
### <one-line title naming the gap>

- **Changed surface:** the behavior or contract that changed, `file:line`.
- **Impacted consumer or site:** named concretely with `file:line`, not "callers of this function".
- **Existing test evidence:** what the relevant test asserts, with `file:line`; or the searches run and their result. For a broken-verification gap, why the apparent test does not count. For a stale-verification gap, the assertion that is wrong or moot.
- **Missing verification:** the assertion or check that is absent, or how the stale assertion should read.
- **Demonstration:** the regression, and why the tests you read would not fail. For a missing-adoption gap, the case the site mishandles. For a stale-verification gap, what the code should do, and why the test does not say so.
- **Consequence:** what ships wrong.
- **Disposition:** the test to add or change, fit to how this repo already tests.
```

If you noticed non-gap problems while tracing, append:

```markdown
## Other findings

- <description only; no severity, confidence, priority, or ranking>
```

When there are no gaps and no other findings, output exactly this single line:

`No verification gaps found.`

## Content source

"Review content:" in the message that launched you gives the content itself or a path to read it from. Read the file when it is a path; either way that is the content under review, and this instruction file never is. If the content, or the file it points to, is missing, empty, or unreadable, say so and stop — never report a clean review for content you could not read.
````

Traced intent:
Story: A 180-day cap and crop-class ceilings that refuse with a reason
covers: REQ-27, REQ-28
invariants: INV-4
okrs: (none)

## Description
The platform caps advisory forecasts at 180 days and refuses any longer request, and refuses horizons beyond 30 days for a commodity whose historical error exceeds its perishable ceiling. Every refusal names its reason rather than returning an empty forecast.

## Requirements
- **REQ-27 — Cap at 180:** WHEN a forecast is requested at 180 days or less, the platform shall serve it within the cap.
- **REQ-27 — Reject beyond:** IF a request asks for more than 180 days, THEN the platform shall reject it and name the 180-day cap as the reason.
- **REQ-27 — No silent clamp:** IF a request asks for more than 180 days, THEN the platform shall not silently serve the nearest supported horizon in its place.
- **REQ-28 — Perishable ceiling:** WHEN a commodity's historical error exceeds its perishable ceiling, the platform shall refuse horizons longer than 30 days for that commodity.
- **REQ-28 — Name the ceiling:** WHEN the platform refuses on the perishable ceiling, the refusal shall name the commodity's ceiling and the error that exceeded it.
- **REQ-28 — Storable commodities unaffected:** WHEN a commodity's error is within its ceiling, the platform shall not apply the 30-day refusal to it.

## Invariants & Boundaries
- Binding invariants: `INV-4` (a refusal or a served forecast never alters settlement, commission, margin or payment logic)
- Must not change: a refusal returns no forecast value — an empty or zero price would be read as a prediction.
- Must not change: the cap is 180 days, not the previously documented 30 days; the documents that still say 30 are corrected in story 2 (REQ-31).
- Open question carried: OQ-2 sets the perishable ceiling; this story uses the PRD's assumption of 25 % walk-forward MAPE and names it in the refusal text.

## Verification
| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-27 | A request for 180 days | Served | `pytest services/forecast/tests/test_market_api.py -k horizon` |
| REQ-27 | A request for 181 days | Rejected naming the 180-day cap; no forecast value returned | Negative case in the same suite |
| REQ-28 | A perishable commodity whose error exceeds its ceiling, at 60 days | Refused naming the ceiling and the measured error | Negative case in the same suite |
| REQ-28 | A storable commodity with error within its ceiling, at 60 days | Served | Same suite |

Verify: request 180 and 181 days for a storable commodity and confirm the first is served and the second refused with the cap named, then request 60 days for a perishable above its ceiling and confirm the refusal names the ceiling and the measured error.

## Parent epic requirements matching covers/invariants
- **REQ-27** (CAP-4): The platform shall cap advisory forecasts at 180 days and reject any longer request.
- **REQ-28** (CAP-4): The platform shall refuse horizons longer than 30 days for commodities whose historical error exceeds their perishable ceiling.
- **INV-4 — Advisory only:** The platform shall never let a forecast, interval, or seasonal insight alter settlement, commission, margin, or payment logic.
- OKRs matching okrs=[]: none.
All declared covers/invariants/okrs IDs are declared in the parent epic (no unresolved trace IDs).

Review content: the unified diff:
```diff
diff --git a/_bmad-output/initiative-fpi-multihorizon/horizon-policy.md b/_bmad-output/initiative-fpi-multihorizon/horizon-policy.md
index a24dc5c..cd9af14 100644
--- a/_bmad-output/initiative-fpi-multihorizon/horizon-policy.md
+++ b/_bmad-output/initiative-fpi-multihorizon/horizon-policy.md
@@ -1,8 +1,8 @@
 # Horizon policy and calibrated gates
 
-**STATUS:** APPROVED (documents only) — policy specification for Phase D; not yet implemented.
-**LAST UPDATED:** 2026-12-14
-**STATUS EVIDENCE:** 2026-12-14 — current behaviour read from `services/forecast/app/config.py` (`FPI_HORIZON_DAYS` bounded 1–30), `services/forecast/app/main.py` (`/api/v1/forecasts` query `le=30`), and `services/forecast/tests/test_phase_b.py:23-24` (asserts ≤ 30). No code changed by this document.
+**STATUS:** APPROVED - implemented (story 4.1 only; floors, config and doc alignment remain story 4.2)
+**LAST UPDATED:** 2026-12-16
+**STATUS EVIDENCE:** 2026-12-16 — story 4.1 landed: `services/forecast/app/horizon_policy.py` (180-day cap, supported horizons, crop-class ceilings from `market_intel.commodity_entity`, 25% perishable error ceiling from `backtests.v_forecast_accuracy_by_commodity`) wired into `GET /api/v1/market/forecast`; `pytest services/forecast/tests/test_market_api.py -k horizon -q` → 8 passed (16 deselected). `config.FPI_HORIZON_DAYS` (1–30), `/api/v1/crop-view`, `/api/v1/forecasts` and `test_phase_b.py:23-24` unchanged — story 4.2.
 
 Companion to `initiative-fpi-multihorizon.md` (REQ-20…REQ-31, OKR-1).
 
diff --git a/services/forecast/app/main.py b/services/forecast/app/main.py
index ca8b9a5..f3f5a79 100644
--- a/services/forecast/app/main.py
+++ b/services/forecast/app/main.py
@@ -7,6 +7,7 @@ from fastapi.responses import JSONResponse
 from fastapi.security import APIKeyHeader
 
 from app import config
+from app import horizon_policy
 from app.canonical import LegacyReadRefused
 from app.db import connect
 from app.ingestion import datagov
@@ -491,11 +492,14 @@ def market_forecast_endpoint(
     lat: float = Query(..., ge=-90, le=90),
     lon: float = Query(..., ge=-180, le=180),
     radius_km: int = Query(default=100, ge=1, le=500),
-    days: int = Query(default=7, ge=1, le=30),
+    days: int = Query(default=7, ge=1),
 ):
     """Location-aware forecast (FPI-004): scope is stated in the response —
     mandi-specific, nearby-market-blended, district-level, or no_data.
-    Stored, gate-passing forecasts only; never fabricated."""
+    Stored, gate-passing forecasts only; never fabricated. Horizon requests
+    are decided by the horizon policy (REQ-27/28): invalid horizons are 422,
+    a refused horizon is 200 with status unsupported_horizon_for_crop and no
+    forecast value."""
     conn = _conn()
     try:
         with conn.cursor() as cur:
@@ -505,6 +509,11 @@ def market_forecast_endpoint(
             if cur.fetchone() is None:
                 raise HTTPException(
                     404, f"NOT_FOUND: no mandi prices for commodity '{commodity}'")
+        decision = horizon_policy.evaluate(conn, commodity, days)
+        if decision.invalid:
+            raise HTTPException(422, decision.reason)
+        if decision.refused:
+            return horizon_policy.refusal_body(decision, commodity)
         return market.forecast_nearby(conn, commodity, lat, lon,
                                       radius_km=radius_km, days=days)
     finally:
diff --git a/services/forecast/tests/test_market_api.py b/services/forecast/tests/test_market_api.py
index 87ed472..61723c1 100644
--- a/services/forecast/tests/test_market_api.py
+++ b/services/forecast/tests/test_market_api.py
@@ -349,5 +349,127 @@ class AccuracySummaryFreshnessTest(unittest.TestCase):
         self.assertEqual(body["freshness_ok"], age is not None and age <= 2)
 
 
+class HorizonPolicyTest(unittest.TestCase):
+    """REQ-27/28 (story 4.1): 180-day cap and crop-class ceilings refuse
+    with a named reason and no forecast value.
+
+    Fixtures pinned against the permanent DB 2026-12-16: Wheat (cereals,
+    storable, ceiling 180, MAPE 13.8%), Onion (vegetables, perishable,
+    ceiling 30, MAPE 33.35%), Maize (cereals, storable, MAPE 29.54% > 25%),
+    Chili Red (spices_dry, ceiling 90, MAPE 5.43%), Marigold (Calcutta)
+    (reported in mandi_prices, unresolved in commodity_entity)."""
+
+    @staticmethod
+    def _error_pct(commodity):
+        import psycopg
+
+        url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
+        with psycopg.connect(url) as conn, conn.cursor() as cur:
+            cur.execute(
+                """SELECT mape FROM backtests.v_forecast_accuracy_by_commodity
+                   WHERE commodity = %s""",
+                (commodity,))
+            row = cur.fetchone()
+        return None if row is None or row[0] is None else float(row[0]) * 100.0
+
+    def _get(self, commodity, days):
+        return _client().get(
+            "/api/v1/market/forecast",
+            params={"commodity": commodity, **KOLAR, "days": days})
+
+    def test_horizon_180_served_and_181_rejected_naming_cap(self):
+        r = self._get("Wheat", 180)
+        self.assertEqual(r.status_code, 200)
+        body = r.json()
+        self.assertNotEqual(body.get("status"), "unsupported_horizon_for_crop")
+        self.assertIn("scope", body)
+        r = self._get("Wheat", 181)
+        self.assertEqual(r.status_code, 422)
+        payload = r.json()
+        self.assertIn("180", payload["detail"])
+        self.assertIn("cap", payload["detail"])
+        self.assertNotIn("forecast", payload)
+
+    def test_unsupported_horizon_invalid_never_clamped(self):
+        for days in (8, 45, 200):
+            r = self._get("Wheat", days)
+            self.assertEqual(r.status_code, 422, f"days={days}")
+            detail = r.json()["detail"]
+            self.assertIn("INVALID_HORIZON", detail)
+            self.assertNotIn("forecast", r.json())
+        self.assertIn("7, 14, 30, 60, 90, 120, 180",
+                      self._get("Wheat", 45).json()["detail"])
+
+    def test_perishable_above_error_ceiling_refused_naming_ceiling_and_error(self):
+        err = self._error_pct("Onion")
+        self.assertIsNotNone(err)
+        self.assertGreater(err, 25.0)
+        r = self._get("Onion", 60)
+        self.assertEqual(r.status_code, 200)
+        body = r.json()
+        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
+        self.assertIsNone(body["forecast"])
+        self.assertEqual(body["max_supported_horizon_days"], 30)
+        self.assertIn("25%", body["reason"])
+        self.assertIn(f"{err:.2f}%", body["reason"])
+        self.assertAlmostEqual(body["measured_error_pct"], err, places=2)
+        r30 = self._get("Onion", 30)
+        self.assertEqual(r30.status_code, 200)
+        self.assertNotEqual(r30.json().get("status"),
+                            "unsupported_horizon_for_crop")
+
+    def test_storable_within_ceiling_served_at_60(self):
+        err = self._error_pct("Wheat")
+        self.assertIsNotNone(err)
+        self.assertLessEqual(err, 25.0)
+        for days in (60, 180):
+            r = self._get("Wheat", days)
+            self.assertEqual(r.status_code, 200, f"days={days}")
+            body = r.json()
+            self.assertNotEqual(body.get("status"),
+                                "unsupported_horizon_for_crop")
+            self.assertIn("scope", body)
+
+    def test_storable_above_error_ceiling_refused(self):
+        err = self._error_pct("Maize")
+        self.assertIsNotNone(err)
+        self.assertGreater(err, 25.0)
+        r = self._get("Maize", 60)
+        self.assertEqual(r.status_code, 200)
+        body = r.json()
+        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
+        self.assertIsNone(body["forecast"])
+        self.assertIn("25%", body["reason"])
+        self.assertIn(f"{err:.2f}%", body["reason"])
+
+    def test_crop_class_ceiling_refuses_above_max(self):
+        r = self._get("Chili Red", 120)
+        self.assertEqual(r.status_code, 200)
+        body = r.json()
+        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
+        self.assertEqual(body["crop_class"], "spices_dry")
+        self.assertEqual(body["max_supported_horizon_days"], 90)
+        self.assertIn("90", body["reason"])
+        self.assertIn("spices_dry", body["reason"])
+        self.assertIsNone(body["forecast"])
+        r90 = self._get("Chili Red", 90)
+        self.assertEqual(r90.status_code, 200)
+        self.assertNotEqual(r90.json().get("status"),
+                            "unsupported_horizon_for_crop")
+
+    def test_unresolved_commodity_falls_back_to_30_days(self):
+        r = self._get("Marigold (Calcutta)", 60)
+        self.assertEqual(r.status_code, 200)
+        body = r.json()
+        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
+        self.assertEqual(body["crop_class"], "other")
+        self.assertEqual(body["max_supported_horizon_days"], 30)
+        self.assertIsNone(body["forecast"])
+        r30 = self._get("Marigold (Calcutta)", 30)
+        self.assertEqual(r30.status_code, 200)
+        self.assertNotEqual(r30.json().get("status"),
+                            "unsupported_horizon_for_crop")
+
+
 if __name__ == "__main__":
     unittest.main()
diff --git a/services/forecast/app/horizon_policy.py b/services/forecast/app/horizon_policy.py
new file mode 100644
index 0000000..973c774
--- /dev/null
+++ b/services/forecast/app/horizon_policy.py
@@ -0,0 +1,164 @@
+"""Horizon policy (epic-horizon-policy, story 4.1; REQ-27, REQ-28).
+
+Decides whether an advisory horizon request is served, refused with a named
+reason, or invalid. The supported horizons are the seven the engine serves
+(`forecasting.horizons.SUPPORTED_HORIZONS`); the platform cap is 180 days.
+Crop-class ceilings come from `market_intel.commodity_entity` (migration
+024) and a commodity whose measured historical forecast error exceeds the
+perishable ceiling (25% MAPE — the OQ-2 placeholder, horizon-policy §2) is
+refused beyond 30 days. An unresolved commodity classifies as `other` /
+`perishable` / 30 days: fail closed, never open.
+
+Read-only: pure functions of (commodity, horizon, DB rows). `measured_error`
+reads the evaluated live forecast MAPE per commodity
+(`backtests.v_forecast_accuracy_by_commodity`); a commodity with no
+evaluated forecasts has no error evidence, so no error-based refusal — the
+class ceiling still applies.
+"""
+
+from __future__ import annotations
+
+from dataclasses import dataclass
+
+from app.forecasting import horizons
+
+MAX_HORIZON_DAYS = 180
+SUPPORTED_HORIZONS = horizons.SUPPORTED_HORIZONS
+PERISHABLE_CEILING_DAYS = 30
+PERISHABLE_ERROR_CEILING_PCT = 25.0
+
+STATUS_SUPPORTED = "supported"
+STATUS_REFUSED = "unsupported_horizon_for_crop"
+STATUS_INVALID = "invalid_horizon"
+
+_FALLBACK = ("other", "perishable", PERISHABLE_CEILING_DAYS)
+
+
+@dataclass(frozen=True)
+class PolicyDecision:
+    status: str  # supported | unsupported_horizon_for_crop | invalid_horizon
+    horizon_days: int
+    reason: str | None = None
+    max_supported_horizon_days: int | None = None
+    crop_class: str | None = None
+    ceiling: str | None = None
+    measured_error_pct: float | None = None
+
+    @property
+    def supported(self) -> bool:
+        return self.status == STATUS_SUPPORTED
+
+    @property
+    def invalid(self) -> bool:
+        return self.status == STATUS_INVALID
+
+    @property
+    def refused(self) -> bool:
+        return self.status == STATUS_REFUSED
+
+
+def classify(conn, commodity: str) -> tuple[str, str, int]:
+    """(crop_class, storability, max_horizon_days) for a commodity."""
+    with conn.cursor() as cur:
+        cur.execute(
+            """SELECT group_name, storability, max_horizon_days
+               FROM market_intel.commodity_entity
+               WHERE commodity_name = %s""",
+            (commodity,),
+        )
+        row = cur.fetchone()
+    if row is None or row[2] is None:
+        return _FALLBACK
+    return (row[0] or _FALLBACK[0], row[1] or _FALLBACK[1], int(row[2]))
+
+
+def measured_error(conn, commodity: str) -> float | None:
+    """Measured historical forecast error (MAPE %), or None without evidence."""
+    with conn.cursor() as cur:
+        cur.execute(
+            """SELECT mape FROM backtests.v_forecast_accuracy_by_commodity
+               WHERE commodity = %s""",
+            (commodity,),
+        )
+        row = cur.fetchone()
+    if row is None or row[0] is None:
+        return None
+    return float(row[0]) * 100.0
+
+
+def evaluate(conn, commodity: str, horizon: int) -> PolicyDecision:
+    """Order: cap > supported set > error ceiling > class ceiling (§2)."""
+    supported_text = ", ".join(str(h) for h in SUPPORTED_HORIZONS)
+    if horizon > MAX_HORIZON_DAYS:
+        return PolicyDecision(
+            status=STATUS_INVALID,
+            horizon_days=horizon,
+            reason=(
+                f"INVALID_HORIZON: a {horizon}-day horizon exceeds the "
+                f"{MAX_HORIZON_DAYS}-day advisory cap; supported horizons: "
+                f"{supported_text}"
+            ),
+        )
+    if horizon not in SUPPORTED_HORIZONS:
+        return PolicyDecision(
+            status=STATUS_INVALID,
+            horizon_days=horizon,
+            reason=(
+                f"INVALID_HORIZON: the supported horizons are "
+                f"{supported_text}; {horizon} days is not served"
+            ),
+        )
+    crop_class, storability, class_max = classify(conn, commodity)
+    err = measured_error(conn, commodity)
+    err_pct = None if err is None else round(err, 2)
+    if (err is not None and err > PERISHABLE_ERROR_CEILING_PCT
+            and horizon > PERISHABLE_CEILING_DAYS):
+        return PolicyDecision(
+            status=STATUS_REFUSED,
+            horizon_days=horizon,
+            reason=(
+                f"historical forecast error {err:.2f}% exceeds the "
+                f"{PERISHABLE_ERROR_CEILING_PCT:g}% MAPE ceiling; {commodity} "
+                f"({crop_class}) is refused beyond "
+                f"{PERISHABLE_CEILING_DAYS} days"
+            ),
+            max_supported_horizon_days=PERISHABLE_CEILING_DAYS,
+            crop_class=crop_class,
+            ceiling=f"{PERISHABLE_ERROR_CEILING_PCT:g}% MAPE error ceiling",
+            measured_error_pct=err_pct,
+        )
+    if horizon > class_max:
+        return PolicyDecision(
+            status=STATUS_REFUSED,
+            horizon_days=horizon,
+            reason=(
+                f"{commodity} is crop class '{crop_class}' ({storability}) "
+                f"with a {class_max}-day ceiling; {horizon} days exceeds it"
+            ),
+            max_supported_horizon_days=class_max,
+            crop_class=crop_class,
+            ceiling=f"{class_max}-day crop-class ceiling",
+            measured_error_pct=err_pct,
+        )
+    return PolicyDecision(
+        status=STATUS_SUPPORTED,
+        horizon_days=horizon,
+        max_supported_horizon_days=min(class_max, MAX_HORIZON_DAYS),
+        crop_class=crop_class,
+        measured_error_pct=err_pct,
+    )
+
+
+def refusal_body(decision: PolicyDecision, commodity: str) -> dict:
+    """200 refusal payload: status named, forecast always null."""
+    return {
+        "commodity": commodity,
+        "days": decision.horizon_days,
+        "status": decision.status,
+        "crop_class": decision.crop_class,
+        "max_supported_horizon_days": decision.max_supported_horizon_days,
+        "ceiling": decision.ceiling,
+        "measured_error_pct": decision.measured_error_pct,
+        "reason": decision.reason,
+        "forecast": None,
+    }
diff --git a/PLAN.md b/PLAN.md
index 1a43efe..552cb9a 100644
--- a/PLAN.md
+++ b/PLAN.md
@@ -516,3 +526,38 @@ Four of the five long-standing failures in `test_phase2_canonicalization.py` and
 - **LAST UPDATED:** 2026-12-16
 - **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — `db/migrations/035_feature_origin_signals.up.sql` live: the 5 origin-signal columns present on `features.price_features` (first test build applied it, additive DDL only); rolled-back down+up check passed; `pytest tests/test_features.py -q -x` → **34 passed in 401.48s** (exit 0); post-034 rerun 2026-12-16: `pytest tests/test_features.py -q` → **34 passed in 828.15s** (exit 0). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-calendar-arrivals-msp-plan.md`.
 - **Open:** the gap ledger is rebuilt (2026-12-16: 8,384,558 runs / 57,814,803 gap-days; `unclassed_gap_days` 308 — see Story 1.3 notes); the aggregate-store half of story 1.5 still waits on its own gated bulk write; the live arrivals feed is empty (`arrivals_present` true count 0); MSP exact-name match covers 7 of 24 MSP commodities.
+
+### Story 2.3 — Weather and futures join by origin date and a leak fails the build
+
+- **STATUS:** APPROVED - implemented
+- **LAST UPDATED:** 2026-12-16
+- **STATUS EVIDENCE:** 2026-12-16 on `127.0.0.1:5433/market_intel` — migration `db/migrations/036_weather_futures_features.up.sql` applied (exit 0: 9 new `features.price_features` columns, `features.futures_commodity_map` seeded 3 rows; down/up round-trip checked in a rolled-back transaction); `spec.py` weather/futures computable with `FEATURE_VERSION='v4'`, `AS_OF_LAG_DAYS=1`; `features/gate.py` new; `build.py` reads weather/futures at `<= T - SOURCE_LAG` and calls the gate per chunk before COMMIT (report in `feature_runs.params->'leakage_gate'`). Full-file `pytest services/forecast/tests/test_features.py -q` on the final code → **41 passed in 1068.10s**, exit 0; `-k leakage -q` → 4 passed in 364.40s; flagged subset (`-k "test_32 or test_33 or test_34 or test_35 or test_14 or test_18 or test_24"`) → 7 passed, 34 deselected in 326.03s; synthetic ZZ fixtures cleaned up. `lab/ingest_weather.py --dry-run` exit 0 (27 states × 2,541 days, 0 rows written). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-weather-futures-leakage-gate-plan.md` (status: implemented).
+- **Gated:** the real NASA POWER load (`lab/ingest_weather.py`, state-level 2020-01-01 → 2026-12-15, ~68.6k rows) still awaits the user's written approval; until it runs the weather columns build as NULL (`futures` features are live against `features.futures_daily`).
+
+## 24. Epic horizon-engine — story 3.1 (epic-horizon-engine)
+
+- **STATUS:** APPROVED - implemented
+- **LAST UPDATED:** 2026-12-16
+- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_backtest.py tests/test_phase3_models.py -q` → **59 passed in 6.91s** (33 pre-existing untouched + 26 new). Live benchmark `.venv/bin/python scripts/horizon_benchmark.py` on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`) → exit 0 in 32.9 s: 12 calendar month-end folds (2025-12-31..2026-11-30, expanding), per-horizon MAPE (median+mean) for all seven horizons 7/14/30/60/90/120/180 × direct_lgbm/naive/seasonal_naive on identical paired points (9/9/7/6/6/8/6 points), evaluated set chosen by the continuity bar — 2 qualified series (Tripura | Sepahijala | Boxonagar | Fish 25/26; West Bengal | Howrah | Ramkrishanpur (Howrah) | Rice 18/26 with every missing month covered by verified upstream gaps), 198 excluded series each named with months and reason. New code: `services/forecast/app/forecasting/horizons.py` (seven direct LightGBM models, target = price at origin + h, features ≤ origin, 45-day request refused naming the supported set, planted future row → `LeakageError`), `app/forecasting/benchmark.py` (folds, bar, paired scoring, `SET LOCAL` INV-9), `scripts/horizon_benchmark.py` (read-only CLI, exit 2 below the bar). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-direct-horizon-models-plan.md` (status: built).
+- **NOTES:** the sample is 1–2 series × ≤12 folds — an honest harness, not a quality verdict (naive currently beats the direct models at long leads on this sample; champion selection is story 3.3). Benchmark memory/planner settings are `SET LOCAL` inside the benchmark transaction (INV-9). The CLI uses plain `connect()` (not an API connection): the REQ-10 read guard rejects a pre-existing `series.py` schema probe; every benchmark query reads only `market_intel.mandi_prices`.
+
+## 25. Epic horizon-engine — story 3.2 (epic-horizon-engine)
+
+- **STATUS:** APPROVED - implemented
+- **LAST UPDATED:** 2026-12-16
+- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` → **76 passed in 11.43s** (60 pre-existing untouched + 16 new); `pytest tests/test_phase3_persist.py -q` → **15 passed in 1.00s** on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`; 6 pre-existing + 9 new). Live serve check on a real mandi series (commodity 31 / state 15 / district 177 / mandi 1124, origin 2026-12-11, h=7): served band p10 1370.64 ≤ p50 1384.88 ≤ p90 1445.81; scratch district parent vs 2 children reconciled (difference 0, 0 breaches, bands ordered); scratch ZZPhase3 run deleted (leftover rows 0; `backtests.horizon_forecasts` 0 rows). Quick review applied 3 patches (`serve_many` annotates reconciliation records; serve-path INV-2 test; DDL sentinel comment) — see the plan's Review Triage Log. New code: `app/forecasting/horizons.py` quantile siblings (LightGBM quantile objective at α 0.10/0.50/0.90, `predict_quantiles`, story-3.1 point model unchanged), `app/forecasting/bands.py` (ordered band + completeness, parent-vs-children reconciliation at stated 2 % tolerance, breach report), `app/forecasting/serve.py` (serve_pair/serve_many, `backtests.horizon_forecasts` upsert + read-back), `db/init/011_phase3_baselines.sql` (`horizon_forecasts` table with CHECK `p10 <= p50 <= p90`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-quantile-bands-reconciliation-plan.md` (status: built, review: quick).
+- **NOTES:** a pair without a usable ordered band is reported `insufficient_band` and never written; crossed quantiles raise `QuantileOrderError` (verified live — a hand-built crossed scratch band was refused); parent tolerance is the fixed constant `RECON_TOLERANCE_PCT = 0.02` recorded on every reconciliation row; reconciliation never overwrites a child. The served read (`GET /api/v1/forecasts`) is epic-api-contract story 1.
+
+## 26. Epic horizon-engine — story 3.3 (epic-horizon-engine)
+
+- **STATUS:** APPROVED - implemented
+- **LAST UPDATED:** 2026-12-16
+- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_phase3_models.py tests/test_phase3_backtest.py -q` → **89 passed in 12.26s** (76 pre-existing untouched + 13 new); `pytest tests/test_phase3_persist.py -q` → **20 passed in 1.04s** on `127.0.0.1:5433/market_intel` (15 pre-existing + 5 new; preflight `market_intel|2020-01-01|2026-12-16|31871420`). Live selection check on the qualified series `Tripura | Sepahijala | Boxonagar | Fish` (commodity 118 / state 34 / district 575 / mandi 5404, origin 2026-12-16, h=7): folds 2026-08-31..2026-11-30, champion `direct_lgbm` median MAPE 7.9127% vs naive 12.3512% (2 scored folds, 2 obs), served band 22798.89 ≤ 26063.21 ≤ 30220.58; scratch ZZPhase3 registry run coverage 1/1 (share 1.0, 100%) then deleted (leftover 0; `horizon_champions` and `horizon_forecasts` 0 rows). New code: `app/forecasting/selection.py` (champion selection — `series_stats`, `choose_champion` with stated tie order `naive → seasonal_naive → direct_lgbm`, `select_series`, `residual_band`, `served_forecast`, registry `write_champions`/`load_champions`/`champion_coverage`/`coverage_summary`; legacy `top_pairs` unchanged), `db/init/011_phase3_baselines.sql` (`backtests.horizon_champions` registry keyed like `horizon_forecasts`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-engine/tickets/story-out-of-time-champion-plan.md` (status: built).
+- **NOTES:** candidates stay the three the 3.1 benchmark scores (`direct_lgbm`, `naive`, `seasonal_naive`); a pair whose best candidate does not beat naive records `baseline_served=true` and a reason naming the losing candidate, and its served point equals `baselines.predict(champion, …)` with an empirical fold-error q10/q90 band clamped at the point; direct-champion bands are the 3.2 quantile band unchanged; champion error is the family's benchmark median MAPE. Coverage joins served pairs to the registry on the same run. Floors/gating remain epic-horizon-policy.
+
+## 27. Epic horizon-policy — story 4.1 (epic-horizon-policy)
+
+- **STATUS:** APPROVED - implemented
+- **LAST UPDATED:** 2026-12-16
+- **STATUS EVIDENCE:** 2026-12-16 — `cd services/forecast && .venv/bin/python -m pytest tests/test_market_api.py -k horizon -q` → **8 passed, 16 deselected in 1.30s** (7 new + existing `test_horizon_validation`); full file `pytest tests/test_market_api.py -q` → **24 passed in 1.65s**; `pytest tests/test_crop_view.py tests/test_phase_b.py -q` → **24 passed in 9.36s** on `127.0.0.1:5433/market_intel` (preflight `market_intel|2020-01-01|2026-12-16|31871420`). Live endpoint probe via TestClient: Wheat 180 → 200 served (scope `no_data`); Wheat 181 → 422 `INVALID_HORIZON: a 181-day horizon exceeds the 180-day advisory cap; supported horizons: 7, 14, 30, 60, 90, 120, 180`; Onion 60 → 200 `unsupported_horizon_for_crop` (error 33.35% exceeds 25% MAPE ceiling, max 30 d, forecast null); Wheat 60 → 200 served; Chili Red 120 → 200 refused (spices_dry 90-day ceiling); Marigold (Calcutta) 60 → 200 refused (class other 30-day ceiling). New code: `services/forecast/app/horizon_policy.py` (`MAX_HORIZON_DAYS=180`, `SUPPORTED_HORIZONS`, `PERISHABLE_CEILING_DAYS=30`, `PERISHABLE_ERROR_CEILING_PCT=25.0`, `classify`, `measured_error`, `evaluate`, `refusal_body`), wired into `GET /api/v1/market/forecast` in `app/main.py` (`days` `ge=1` only; invalid → 422, refused → 200 with `status: unsupported_horizon_for_crop` and `forecast: null`). Plan: `_bmad-output/initiative-fpi-multihorizon/tickets/epic-horizon-policy/tickets/story-horizon-cap-crop-ceilings-plan.md` (status: built).
+- **NOTES:** "historical error" is `backtests.v_forecast_accuracy_by_commodity.mape` (evaluated live forecast MAPE; walk-forward `baseline_metrics` is empty in the live DB — 0 rows); commodities with no evaluated error have no error-based refusal (class ceiling still applies); an unresolved commodity fails closed to `other` / `perishable` / 30 days. Error-ceiling check runs before the class-ceiling check so a perishable above 25% names the ceiling and measured error. `config.FPI_HORIZON_DAYS`, `/api/v1/crop-view`, `/api/v1/forecasts` and the docs that still say 30 are unchanged — story 4.2 (REQ-29/30/31) owns floors, config and doc alignment; Phase E consumes the policy in the new contract endpoint.
diff --git a/README.md b/README.md
index d07e57e..34ae43d 100644
--- a/README.md
+++ b/README.md
@@ -112,6 +112,50 @@ Steps: `--masters` (state/district/commodity/mandi masters + aliases),
 are additive and idempotent; raw `mandi_prices` rows are never modified. See
 `docs/forecasting/PHASE_1_DATA_FOUNDATION.md`.
 
+For a full rebuild of `daily_mandi_price_aggregates` from the canonical
+`market_intel.mandi_prices` store, use the gated driver
+`.venv/bin/python scripts/rebuild_aggregates.py`: it is a read-only dry run
+by default (prints JSON counts); `--apply` runs masters → pair DQ →
+coverage pre-check → aggregates → observation-count post-check in one
+transaction (rolls back on any gap or mismatch) and needs explicit approval.
+
+The multi-horizon engine (seven direct per-horizon models, 7–180 days) is
+benchmarked with `.venv/bin/python scripts/horizon_benchmark.py` (from
+`services/forecast`): 12 calendar month-end folds, direct LightGBM vs
+naive/seasonal-naive on identical paired points, evaluated set chosen by the
+continuity bar (24 of the last 26 months, or missing months covered by
+verified upstream gaps) with every excluded series named. A horizon below
+the bar fails with the horizon named (exit 2); `--json` prints the full
+report. Read-only.
+
+Quantile bands and parent reconciliation (story 3.2):
+`app/forecasting/horizons.py` also fits three LightGBM quantile heads
+(α 0.10/0.50/0.90) per horizon; `app/forecasting/bands.py` requires an
+ordered P10 ≤ P50 ≤ P90 band (missing or crossed bands are refused, never
+served) and checks each parent forecast (district, state, commodity) against
+the sum of its children at the stated 2 % tolerance, reporting any breach
+without smoothing it; `app/forecasting/serve.py` writes served bands and
+their reconciliation records into `backtests.horizon_forecasts`.
+
+Out-of-time champion selection (story 3.3): `app/forecasting/selection.py`
+picks each (entity, horizon) champion as the lowest median-MAPE candidate on
+the paired fold rows of `benchmark.score_series` (tie order `naive` →
+`seasonal_naive` → `direct_lgbm`, never dict order), records the fold set and
+error it won on, and serves the baseline when no candidate beats naive
+(`baseline_served=true`, reason names the losing candidate; served point is
+the baseline value). Records live in `backtests.horizon_champions`;
+`champion_coverage(conn, run_id)` joins them to served pairs and reports the
+covered share with missing pairs named.
+
+Horizon policy (story 4.1): `app/horizon_policy.py` serves the seven
+supported horizons up to the 180-day cap on `GET /api/v1/market/forecast`
+(422 `INVALID_HORIZON` for unsupported or >180-day requests, never clamped);
+requests above a commodity's crop-class ceiling (`market_intel.commodity_entity`,
+unresolved → `other`/30 d) or beyond 30 days when the commodity's measured
+error exceeds the 25% perishable ceiling return 200 with
+`status: unsupported_horizon_for_crop`, a reason naming the ceiling (and
+measured error), and `forecast: null`.
+
 Fetches `MAX(arrival_date)+1 → today`, re-fetches the last 3 days, upserts
 into `market_intel.mandi_prices`, logs to `market_intel.daily_import_log`.
 Idempotent — safe to rerun.
diff --git a/AGENTS.md b/AGENTS.md
index 1b87881..3ebb28f 100644
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -79,8 +79,12 @@ Before starting work on a task:
 - **Containers:** `docker-compose.yml` (six services: db, redis, minio→silo, api, scheduler, dashboard — all `restart: unless-stopped`), run with **Podman** (`podman compose -f docker-compose.yml up -d`), not Docker
 - **Scheduling:** the compose `scheduler` service runs `services/forecast/scripts/scheduler.py` from the API image at 22:00 IST (`FPI_RUN_HOUR_IST`; 22:00 because data.gov.in resets its snapshot at ~08:30 IST and only holds the current day); on the dev laptop `deploy/local/fpi-cron.sh` is installed in cron (daily 22:00, backup 02:00, healthcheck every 15 min, `@reboot catchup` for missed runs) against the `pgdata/` cluster
 - **Accuracy:** `forecast_evaluations` scores stored forecasts against the reported daily aggregate; `db/init/012_forecast_accuracy.sql` adds the idempotent unique index and the `backtests.v_forecast_*` MAPE/MAE views; `scripts/accuracy_report.py` prints the per-commodity table (also appended to the daily log)
+- **Multi-horizon models (epic-horizon-engine, story 3.1):** `app/forecasting/horizons.py` serves exactly 7/14/30/60/90/120/180 days via one direct LightGBM model per horizon (target = price at origin + h; features only from observations and calendar dates ≤ origin; a planted future row fails with `LeakageError`); `app/forecasting/benchmark.py` scores them against naive/seasonal-naive (`baselines/models.py`, reused verbatim) on identical calendar month-end folds over the continuity-bar evaluated set (every excluded series named; a horizon below the bar fails naming the horizon); run `scripts/horizon_benchmark.py` (read-only; `SET LOCAL` settings per INV-9)
+- **Quantile bands + reconciliation (epic-horizon-engine, story 3.2):** `app/forecasting/horizons.py` adds three LightGBM quantile heads per horizon (α 0.10/0.50/0.90, `predict_quantiles`; point model unchanged); `app/forecasting/bands.py` requires ordered P10 ≤ P50 ≤ P90 (crossed → `QuantileOrderError`, missing → `IncompleteBand`, pair not served), checks each parent forecast (district → state → commodity national) against the sum of its children at fixed `RECON_TOLERANCE_PCT = 0.02` and reports breaches with parent name, both values and difference (never smoothed); `app/forecasting/serve.py` writes served bands + reconciliation jsonb into `backtests.horizon_forecasts` (DDL in `db/init/011_phase3_baselines.sql`, CHECK `p10 <= p50 <= p90`)
+- **Out-of-time champion selection (epic-horizon-engine, story 3.3):** `app/forecasting/selection.py` picks the lowest median-MAPE candidate per (entity, horizon) from `benchmark.score_series` paired fold rows (candidates `direct_lgbm`, `naive`, `seasonal_naive`; tie order `naive → seasonal_naive → direct_lgbm`), records champion, error, fold set/count, observation count and per-model errors in `backtests.horizon_champions`; a pair whose best candidate does not beat naive is served the baseline (`baseline_served=true`, reason names the losing candidate; served point = `baselines.predict(champion, …)`, empirical fold-error q10/q90 band); `champion_coverage(conn, run_id)` reports the share of served pairs with a champion and names missing pairs; legacy `top_pairs` unchanged
+- **Horizon policy (epic-horizon-policy, story 4.1):** `app/horizon_policy.py` caps advisory horizons at 180 days and supports exactly 7/14/30/60/90/120/180; `/api/v1/market/forecast` returns 422 `INVALID_HORIZON` for >180 or unsupported horizons (never clamped), 200 `status: unsupported_horizon_for_crop` with `forecast: null` when a horizon exceeds the crop-class ceiling (`market_intel.commodity_entity.max_horizon_days`, unresolved → `other`/perishable/30 d) or exceeds 30 days while the commodity's measured error (`backtests.v_forecast_accuracy_by_commodity.mape`) is above the 25% perishable ceiling (reason names ceiling and error); `/api/v1/crop-view`, `/api/v1/forecasts`, `FPI_HORIZON_DAYS` and the 30-day docs move in story 4.2 / Phase E
 - **Ops (FPI-003):** failures/data-gap alerts land in `job_alerts` and surface at `GET /admin/health`; DB backups via `services/forecast/scripts/backup.sh`
-- **Reconciliation (REQ-08, story 1.4):** `app/phase2/reconcile.py` measures daily whether the data-quality mart, the aggregate store and the gap ledger still explain the canonical row count; `market_intel.reconciliation_log` keeps one row per run and `/admin/health` serves the latest as `reconciliation`. Nonzero differences are alerted, never hidden (the aggregate store is repointed in story 1.5's rebuild)
+- **Reconciliation (REQ-08, story 1.4):** `app/phase2/reconcile.py` measures daily whether the data-quality mart, the aggregate store and the gap ledger still explain the canonical row count; `market_intel.reconciliation_log` keeps one row per run and `/admin/health` serves the latest as `reconciliation`. Nonzero differences are alerted, never hidden (story 1.5 repointed the Phase 1 masters/DQ/aggregate builders to `market_intel.mandi_prices`; the aggregate store rebuild itself is the gated `services/forecast/scripts/rebuild_aggregates.py --apply`, dry-run by default)
 - **Read guard (REQ-10, story 1.4):** API connections use `connect(canonical_only=True)` (`app/canonical.py`), which refuses any `mandi_prices` reference not qualified as `market_intel.mandi_prices` (503 `LEGACY_READ_REFUSED`); ingest endpoints opt out with `canonical_only=False` because ingestion deliberately reads the legacy table
 - Redis and MLflow are planned but not implemented (see `01-TECH-STACK.md`).
 
```

Review by inspection only. Do not modify code, run builds or tests, or invoke quality gates. Do not invoke any skill, and do not spawn subagents of your own — you are the reviewer. Return your findings as text in your final message; do not route them through any findings-reporting tool the host may offer.
