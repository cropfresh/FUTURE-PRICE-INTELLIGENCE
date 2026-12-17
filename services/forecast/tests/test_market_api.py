"""FPI-004: /api/v1/market/rates-nearby and /api/v1/market/forecast tests.

Runs against the live dev DB via TestClient, same pattern as
test_crop_view.py. Freshness-band unit tests run offline.
"""
import os
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.market import freshness

import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

DATABASE_URL_ENV = {
    "DATABASE_URL": os.environ.get(
        "DATABASE_URL",
        "postgres://cropfresh:cropfresh-dev-only@localhost:5433/market_intel"),
}

KOLAR = {"lat": 13.13, "lon": 78.13}


def _client():
    return TestClient(app)


def _a_commodity():
    """Any commodity that actually has price rows (skip-if-none guard)."""
    import psycopg

    url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        # Qualified: the fixtures read the canonical store, the same table the
        # endpoints serve — a bare name would resolve to the legacy table.
        # The most-reported commodity of the latest day, via the arrival_date
        # index (a full-table GROUP BY here exceeded the 180 s statement
        # timeout on the 31.8M-row dev cluster, 2026-12-15).
        cur.execute(
            """WITH latest AS (SELECT max(arrival_date) AS d
                               FROM market_intel.mandi_prices)
               SELECT p.commodity_name, latest.d
               FROM market_intel.mandi_prices p, latest
               WHERE p.arrival_date = latest.d
               GROUP BY p.commodity_name, latest.d
               ORDER BY count(*) DESC LIMIT 1""")
        row = cur.fetchone()
    return (row[0], row[1]) if row else (None, None)


def _commodity_absent_near_kolar():
    """A commodity reported on the latest day but with no row in the last 33
    days at any mandi within 100 km of Kolar (the endpoint's 30-day window
    plus slack). Returns (name, as_of) or (None, None)."""
    import math

    import psycopg

    radius, lat, lon = 100, KOLAR["lat"], KOLAR["lon"]
    dlat = radius / 111.045
    dlon = radius / (111.045 * max(math.cos(math.radians(lat)), 0.01))
    url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
    with psycopg.connect(url) as conn, conn.cursor() as cur:
        cur.execute(
            """WITH latest AS (SELECT max(arrival_date) AS d
                               FROM market_intel.mandi_prices),
                     c AS (
                     SELECT DISTINCT commodity_name
                     FROM market_intel.mandi_prices, latest
                     WHERE arrival_date = latest.d ORDER BY 1 LIMIT 6)
               SELECT c.commodity_name, latest.d FROM c, latest
               WHERE NOT EXISTS (
                     SELECT 1 FROM market_intel.mandi_prices p
                     WHERE p.commodity_name = c.commodity_name
                       AND p.arrival_date >= latest.d - 33
                       AND p.market_name IN (SELECT mandi FROM mandi_geo
                           WHERE lat BETWEEN %s AND %s
                             AND lon BETWEEN %s AND %s))
               ORDER BY 1 LIMIT 1""",
            (lat - dlat, lat + dlat, lon - dlon, lon + dlon))
        row = cur.fetchone()
    return (row[0], row[1]) if row else (None, None)


class FreshnessBandsTest(unittest.TestCase):
    def test_bands(self):
        self.assertEqual(freshness(None), "no_data")
        self.assertEqual(freshness(0), "fresh")
        self.assertEqual(freshness(2), "fresh")
        self.assertEqual(freshness(3), "recent")
        self.assertEqual(freshness(7), "recent")
        self.assertEqual(freshness(8), "stale")


class RatesNearbyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commodity, cls.as_of = _a_commodity()
        assert cls.commodity, "dev db has no mandi_prices rows to test against"
        cls.sparse_commodity, cls.sparse_as_of = _commodity_absent_near_kolar()
        assert cls.sparse_commodity, (
            "every commodity reported on the latest day also has a row within "
            "100 km of Kolar — rewrite the no-recent-data fixture")

    def test_valid_commodity_and_location(self):
        r = _client().get("/api/v1/market/rates-nearby",
                          params={"commodity": self.commodity, **KOLAR,
                                  "radius_km": 100})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        for key in ("commodity", "as_of", "origin", "radius_km", "mandis",
                    "mandis_total", "with_data_count", "best", "warnings",
                    "no_data"):
            self.assertIn(key, body)
        self.assertEqual(body["commodity"], self.commodity)
        for m in body["mandis"]:
            for key in ("mandi", "district", "state", "lat", "lon",
                        "distance_km", "price", "price_change_7d_pct",
                        "data_freshness", "has_recent_data"):
                self.assertIn(key, m)
            if m["price"]:
                for key in ("arrival_date", "min_price", "max_price",
                            "modal_price"):
                    self.assertIn(key, m["price"])
                self.assertLessEqual(m["price"]["arrival_date"], self.as_of.isoformat())
        # Sorted by distance, ascending.
        dists = [m["distance_km"] for m in body["mandis"]]
        self.assertEqual(dists, sorted(dists))
        # best is the max modal price among all with-data mandis within the
        # radius, which can be beyond the 25 nearest returned in `mandis`.
        # `no_data`/`with_data_count` describe the full nearby set, not the
        # truncated page, so judge them together.
        with_data = [m for m in body["mandis"] if m["price"]]
        self.assertEqual(body["no_data"], body["with_data_count"] == 0)
        if body["with_data_count"]:
            self.assertIsNotNone(body["best"])
            if with_data:
                self.assertGreaterEqual(
                    body["best"]["modal_price"],
                    max(m["price"]["modal_price"] for m in with_data))
        else:
            self.assertTrue(body["no_data"])

    def test_radius_filtering(self):
        client = _client()
        wide = client.get("/api/v1/market/rates-nearby",
                          params={"commodity": self.commodity, **KOLAR,
                                  "radius_km": 100}).json()
        narrow = client.get("/api/v1/market/rates-nearby",
                            params={"commodity": self.commodity, **KOLAR,
                                    "radius_km": 25}).json()
        self.assertLessEqual(narrow["mandis_total"], wide["mandis_total"])
        for m in narrow["mandis"]:
            self.assertLessEqual(m["distance_km"], 25.0)

    def test_missing_commodity_404(self):
        r = _client().get("/api/v1/market/rates-nearby",
                          params={"commodity": "Does Not Exist Commodity",
                                  **KOLAR})
        self.assertEqual(r.status_code, 404)
        self.assertIn("NOT_FOUND", r.json()["detail"])

    def test_no_nearby_mandis(self):
        # Middle of the Indian Ocean — coordinates with no mandi within 100 km.
        r = _client().get("/api/v1/market/rates-nearby",
                          params={"commodity": self.commodity,
                                  "lat": -20.0, "lon": 70.0,
                                  "radius_km": 100})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["mandis_total"], 0)
        self.assertEqual(body["mandis"], [])
        self.assertTrue(body["no_data"])
        self.assertIsNone(body["best"])
        self.assertTrue(any("No mandi within" in w for w in body["warnings"]))

    def test_no_recent_price_data_lists_mandis_without_prices(self):
        # Fixture picks a commodity reported on the latest canonical day but
        # with no row in the last 33 days at any mandi within 100 km of Kolar
        # (re-verified 2026-12-15: the original pinned example, Rice, began
        # reporting near Kolar on 2026-12-13+ and drifted the old test).
        # Mandis must be listed without prices, never with invented rates.
        r = _client().get(
            "/api/v1/market/rates-nearby",
            params={"commodity": self.sparse_commodity, **KOLAR,
                    "radius_km": 100})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertGreater(body["mandis_total"], 0)
        self.assertTrue(body["no_data"])
        self.assertEqual(body["with_data_count"], 0)
        self.assertIsNone(body["best"])
        self.assertTrue(all(m["price"] is None for m in body["mandis"]))
        self.assertTrue(all(not m["has_recent_data"] for m in body["mandis"]))
        self.assertTrue(any("No mandi within" in w for w in body["warnings"]))


class MarketForecastTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commodity, cls.as_of = _a_commodity()
        assert cls.commodity, "dev db has no mandi_prices rows to test against"

    def test_horizon_validation(self):
        client = _client()
        for days in (0, 31, 45, -7):
            r = client.get("/api/v1/market/forecast",
                           params={"commodity": self.commodity, **KOLAR,
                                   "days": days})
            self.assertEqual(r.status_code, 422, f"days={days}")
        r = client.get("/api/v1/market/forecast",
                       params={"commodity": self.commodity, **KOLAR,
                               "days": 30})
        self.assertEqual(r.status_code, 200)

    def test_forecast_scope_is_stated(self):
        body = _client().get("/api/v1/market/forecast",
                             params={"commodity": self.commodity, **KOLAR,
                                     "radius_km": 100, "days": 7}).json()
        self.assertIn(body["scope"], ("mandi-specific", "nearby-market-blended",
                                      "district-level", "no_data"))
        if body["scope"] == "no_data":
            self.assertTrue(body["warnings"])
            if body["forecast"]:
                self.assertEqual(body["forecast"]["rows"], [])
        else:
            rows = body["forecast"]["rows"]
            self.assertLessEqual(len(rows), 7)
            dates = [r0["date"] for r0 in rows]
            self.assertEqual(dates, sorted(dates))
            if body["scope"] == "nearby-market-blended":
                self.assertGreaterEqual(len(body["source_mandis"]), 2)
            for r0 in rows:
                self.assertIn("sources", r0)

    def test_missing_commodity_404(self):
        r = _client().get("/api/v1/market/forecast",
                          params={"commodity": "Does Not Exist Commodity",
                                  **KOLAR})
        self.assertEqual(r.status_code, 404)

    def test_no_data_is_not_fabricated(self):
        # Ragi near Kolar has no fresh reports in the real db (verified
        # 2026-11-26); the endpoint must answer no_data, not invent prices.
        body = _client().get("/api/v1/market/forecast",
                             params={"commodity": "Ragi (Finger Millet)",
                                     **KOLAR, "radius_km": 100}).json()
        self.assertEqual(body["scope"], "no_data")
        self.assertTrue(any("No forecast available" in w
                            for w in body["warnings"]))


class StalenessTest(unittest.TestCase):
    """REQ-11 offline: stale is flagged the moment the canonical as-of ages
    past the 2-day freshness budget (or is unknown), never hidden."""

    def test_staleness_thresholds(self):
        from app.main import staleness
        self.assertFalse(staleness(0))
        self.assertFalse(staleness(2))
        self.assertTrue(staleness(3))
        self.assertTrue(staleness(None))


class CanonicalGuardTest(unittest.TestCase):
    """REQ-10: a read that would resolve mandi_prices to the legacy
    public.mandi_prices fails rather than serves."""

    def test_guard_refuses_bare_and_public_qualified(self):
        from app.canonical import LegacyReadRefused
        from app.db import connect
        with connect(canonical_only=True) as conn, conn.cursor() as cur:
            for sql in ("SELECT count(*) FROM mandi_prices",
                        "SELECT count(*) FROM public.mandi_prices",
                        "SELECT count(*)\n  FROM public.mandi_prices"):
                with self.assertRaises(LegacyReadRefused):
                    cur.execute(sql)

    def test_guard_allows_the_qualified_canonical_read(self):
        from app.db import connect
        with connect(canonical_only=True) as conn, conn.cursor() as cur:
            # Bounded read: the point is that the guard lets the canonical
            # table through, not the exact row count — a full count(*) on the
            # 31.8M-row dev cluster can exceed the suite's 180 s timeout.
            cur.execute(
                """SELECT count(*) FROM (SELECT 1 FROM market_intel.mandi_prices
                   LIMIT 10000) t""")
            (n,) = cur.fetchone()
        self.assertGreater(n, 0)

    def test_guard_scans_composed_queries_too(self):
        # A composed query is not a str; the guard must render and scan it,
        # or sql.SQL() would be a way around REQ-10.
        from psycopg import sql as psql

        from app.canonical import LegacyReadRefused
        from app.db import connect
        with connect(canonical_only=True) as conn, conn.cursor() as cur:
            bare = psql.SQL("SELECT count(*) FROM {}").format(
                psql.SQL("public.mandi_prices"))
            with self.assertRaises(LegacyReadRefused):
                cur.execute(bare)
            qualified = psql.SQL(
                "SELECT count(*) FROM (SELECT 1 FROM {} LIMIT 10000) t"
                ).format(psql.SQL("market_intel.mandi_prices"))
            cur.execute(qualified)
            (n,) = cur.fetchone()
        self.assertGreater(n, 0)

    def test_plain_connections_keep_ingest_reads(self):
        # Ingestion deliberately counts the legacy table while landing rows;
        # those connections opt out of the guard.
        from app.db import connect
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM public.mandi_prices")
            (n,) = cur.fetchone()
        self.assertGreater(n, 0)

    def test_api_maps_refusal_to_503(self):
        from unittest.mock import patch

        from app import main as main_module
        from app.canonical import LegacyReadRefused
        with patch.object(main_module, "connect",
                          side_effect=LegacyReadRefused(
                              "LEGACY_READ_REFUSED: refused")):
            r = _client().get("/api/v1/prices/current")
        self.assertEqual(r.status_code, 503)
        self.assertIn("LEGACY_READ_REFUSED", r.json()["detail"])


class AccuracySummaryFreshnessTest(unittest.TestCase):
    """REQ-11: the summary's ingestion provenance is the canonical store's
    own as-of date, with stale flagged against the 2-day budget."""

    def test_summary_reports_canonical_as_of_and_stale(self):
        r = _client().get("/api/v1/accuracy/summary")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        for key in ("data_as_of", "stale", "last_successful_ingestion",
                    "freshness_ok", "data_freshness_age_days"):
            self.assertIn(key, body)
        self.assertEqual(body["last_successful_ingestion"], body["data_as_of"])
        self.assertEqual(body["stale"], not body["freshness_ok"])
        age = body["data_freshness_age_days"]
        self.assertEqual(body["freshness_ok"], age is not None and age <= 2)


class HorizonPolicyTest(unittest.TestCase):
    """REQ-27/28 (story 4.1): 180-day cap and crop-class ceilings refuse
    with a named reason and no forecast value.

    Fixtures pinned against the permanent DB 2026-12-16: Wheat (cereals,
    storable, ceiling 180, MAPE 13.8%), Onion (vegetables, perishable,
    ceiling 30, MAPE 33.35%), Maize (cereals, storable, MAPE 29.54% > 25%),
    Chili Red (spices_dry, ceiling 90, MAPE 5.43%), Marigold (Calcutta)
    (reported in mandi_prices, unresolved in commodity_entity)."""

    @staticmethod
    def _error_pct(commodity):
        import psycopg

        url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
        with psycopg.connect(url) as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT mape FROM backtests.v_forecast_accuracy_by_commodity
                   WHERE commodity = %s""",
                (commodity,))
            row = cur.fetchone()
        return None if row is None or row[0] is None else float(row[0]) * 100.0

    def _get(self, commodity, days):
        return _client().get(
            "/api/v1/market/forecast",
            params={"commodity": commodity, **KOLAR, "days": days})

    def test_horizon_180_served_and_181_rejected_naming_cap(self):
        r = self._get("Wheat", 180)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertNotEqual(body.get("status"), "unsupported_horizon_for_crop")
        self.assertIn("scope", body)
        r = self._get("Wheat", 181)
        self.assertEqual(r.status_code, 422)
        payload = r.json()
        self.assertIn("180", payload["detail"])
        self.assertIn("cap", payload["detail"])
        self.assertNotIn("forecast", payload)

    def test_unsupported_horizon_invalid_never_clamped(self):
        for days in (8, 45, 200):
            r = self._get("Wheat", days)
            self.assertEqual(r.status_code, 422, f"days={days}")
            detail = r.json()["detail"]
            self.assertIn("INVALID_HORIZON", detail)
            self.assertNotIn("forecast", r.json())
        self.assertIn("7, 14, 30, 60, 90, 120, 180",
                      self._get("Wheat", 45).json()["detail"])

    def test_perishable_above_error_ceiling_refused_naming_ceiling_and_error(self):
        err = self._error_pct("Onion")
        self.assertIsNotNone(err)
        self.assertGreater(err, 25.0)
        r = self._get("Onion", 60)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
        self.assertIsNone(body["forecast"])
        self.assertEqual(body["max_supported_horizon_days"], 30)
        self.assertIn("25%", body["reason"])
        self.assertIn(f"{err:.2f}%", body["reason"])
        self.assertAlmostEqual(body["measured_error_pct"], err, places=2)
        r30 = self._get("Onion", 30)
        self.assertEqual(r30.status_code, 200)
        self.assertNotEqual(r30.json().get("status"),
                            "unsupported_horizon_for_crop")

    def test_storable_within_ceiling_served_at_60(self):
        err = self._error_pct("Wheat")
        self.assertIsNotNone(err)
        self.assertLessEqual(err, 25.0)
        for days in (60, 180):
            r = self._get("Wheat", days)
            self.assertEqual(r.status_code, 200, f"days={days}")
            body = r.json()
            self.assertNotEqual(body.get("status"),
                                "unsupported_horizon_for_crop")
            self.assertIn("scope", body)

    def test_storable_above_error_ceiling_refused(self):
        err = self._error_pct("Maize")
        self.assertIsNotNone(err)
        self.assertGreater(err, 25.0)
        r = self._get("Maize", 60)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
        self.assertIsNone(body["forecast"])
        self.assertIn("25%", body["reason"])
        self.assertIn(f"{err:.2f}%", body["reason"])

    def test_crop_class_ceiling_refuses_above_max(self):
        r = self._get("Chili Red", 120)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
        self.assertEqual(body["crop_class"], "spices_dry")
        self.assertEqual(body["max_supported_horizon_days"], 90)
        self.assertIn("90", body["reason"])
        self.assertIn("spices_dry", body["reason"])
        self.assertIsNone(body["forecast"])
        r90 = self._get("Chili Red", 90)
        self.assertEqual(r90.status_code, 200)
        self.assertNotEqual(r90.json().get("status"),
                            "unsupported_horizon_for_crop")

    def test_unresolved_commodity_falls_back_to_30_days(self):
        r = self._get("Marigold (Calcutta)", 60)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
        self.assertEqual(body["crop_class"], "other")
        self.assertEqual(body["max_supported_horizon_days"], 30)
        self.assertIsNone(body["forecast"])
        r30 = self._get("Marigold (Calcutta)", 30)
        self.assertEqual(r30.status_code, 200)
        self.assertNotEqual(r30.json().get("status"),
                            "unsupported_horizon_for_crop")

    def test_no_error_evidence_uses_class_ceiling_only(self):
        # Spinach: leafy_vegetables 14-day ceiling, no accuracy row.
        self.assertIsNone(self._error_pct("Spinach"))
        r = self._get("Spinach", 30)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["status"], "unsupported_horizon_for_crop")
        self.assertEqual(body["crop_class"], "leafy_vegetables")
        self.assertEqual(body["max_supported_horizon_days"], 14)
        self.assertIsNone(body["measured_error_pct"])
        self.assertIn("14", body["reason"])
        r14 = self._get("Spinach", 14)
        self.assertEqual(r14.status_code, 200)
        self.assertNotEqual(r14.json().get("status"),
                            "unsupported_horizon_for_crop")

    def test_error_ceiling_boundary_is_strict(self):
        from unittest import mock

        import psycopg

        from app import horizon_policy

        url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
        with psycopg.connect(url) as conn:
            with mock.patch.object(horizon_policy, "measured_error",
                                   return_value=25.0):
                at_ceiling = horizon_policy.evaluate(conn, "Wheat", 60)
            with mock.patch.object(horizon_policy, "measured_error",
                                   return_value=25.01):
                above = horizon_policy.evaluate(conn, "Wheat", 60)
        self.assertTrue(at_ceiling.supported)
        self.assertEqual(at_ceiling.max_supported_horizon_days, 180)
        self.assertTrue(above.refused)
        self.assertEqual(above.max_supported_horizon_days, 30)

    def test_policy_invalid_horizon_returns_string_detail(self):
        for days in (31, 45):
            r = self._get("Wheat", days)
            self.assertEqual(r.status_code, 422, f"days={days}")
            detail = r.json()["detail"]
            self.assertIsInstance(detail, str)
            self.assertIn("INVALID_HORIZON", detail)
        r = self._get("Wheat", 0)
        self.assertEqual(r.status_code, 422)
        self.assertIsInstance(r.json()["detail"], list)


if __name__ == "__main__":
    unittest.main()
