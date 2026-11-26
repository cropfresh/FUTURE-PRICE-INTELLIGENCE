"""FPI-004: /api/v1/market/rates-nearby and /api/v1/market/forecast tests.

Runs against the live dev DB via TestClient, same pattern as
test_crop_view.py. Freshness-band unit tests run offline.
"""
import os
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.market import freshness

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
        cur.execute(
            """SELECT commodity, max(arrival_date) FROM mandi_prices
               GROUP BY commodity ORDER BY count(*) DESC LIMIT 1""")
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
        if not cls.commodity:
            raise unittest.SkipTest("no mandi_prices rows in dev db")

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
        # best is the max modal price among with-data mandis.
        with_data = [m for m in body["mandis"] if m["price"]]
        if with_data:
            self.assertIsNotNone(body["best"])
            self.assertEqual(body["best"]["modal_price"],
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
        # Find a commodity whose nearest fresh report is far from Kolar,
        # i.e. a real no-data case inside the 100 km radius.
        import psycopg

        url = os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"])
        with psycopg.connect(url) as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT p.commodity, count(*) FROM mandi_prices p
                   WHERE p.commodity IN (SELECT commodity FROM mandi_prices)
                   GROUP BY p.commodity
                   ORDER BY p.commodity LIMIT 200""")
            commodities = [r0[0] for r0 in cur.fetchall()]
        found = None
        for cand in commodities:
            body = _client().get(
                "/api/v1/market/rates-nearby",
                params={"commodity": cand, **KOLAR, "radius_km": 100}).json()
            if body.get("no_data") and body["mandis_total"] > 0:
                found = (cand, body)
                break
        if not found:
            self.skipTest("every commodity has data within 100 km of Kolar")
        cand, body = found
        self.assertTrue(all(m["price"] is None for m in body["mandis"]))
        self.assertTrue(all(not m["has_recent_data"] for m in body["mandis"]))
        self.assertTrue(any("No mandi within" in w for w in body["warnings"]))


class MarketForecastTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commodity, cls.as_of = _a_commodity()
        if not cls.commodity:
            raise unittest.SkipTest("no mandi_prices rows in dev db")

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


if __name__ == "__main__":
    unittest.main()
