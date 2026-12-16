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


if __name__ == "__main__":
    unittest.main()
