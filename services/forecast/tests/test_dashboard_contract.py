"""Dashboard→API contract tests for the routes the FPI dashboard calls.

These exercise the REAL app against the REAL database (DATABASE_URL, port
5433 in dev) — no stubs for the data paths. They lock the contract the
dashboard pages depend on:

  /  prices page        → GET /api/v1/prices/current  (results[] rows)
  /  history refetch    → GET /api/v1/prices/history   (validated range)
  /forecast page        → GET /api/v1/forecasts        (commodity+mandi required)
  /futures page         → GET /api/v1/futures          (commodity required)
  /accuracy page        → GET /api/v1/forecasts/accuracy
  /best-price page      → GET /api/v1/commodities      (commodities[].commodity)

Run:  DATABASE_URL=... python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

client = TestClient(app)


class CommoditiesContract(unittest.TestCase):
    def test_commodities_list_shape(self):
        """best-price and futures/accuracy pages read commodities[].commodity."""
        r = client.get("/api/v1/commodities")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIn("commodities", body)
        self.assertIsInstance(body["commodities"], list)
        if body["commodities"]:
            first = body["commodities"][0]
            for key in ("commodity", "markets", "as_of"):
                self.assertIn(key, first)


class PricesCurrentContract(unittest.TestCase):
    def test_current_prices_shape_and_limit(self):
        r = client.get("/api/v1/prices/current", params={"limit": 5})
        self.assertEqual(r.status_code, 200)
        rows = r.json()["results"]
        self.assertLessEqual(len(rows), 5)
        for row in rows:
            # the dashboard renders these exact fields
            for key in ("commodity", "mandi", "arrival_date", "modal_price"):
                self.assertIn(key, row)

    def test_limit_capped_at_500(self):
        r = client.get("/api/v1/prices/current", params={"limit": 501})
        self.assertEqual(r.status_code, 422)


class ForecastsContract(unittest.TestCase):
    def test_missing_pair_rejected_422(self):
        """The forecast page always sends commodity+mandi; bare calls must 422."""
        r = client.get("/api/v1/forecasts", params={"days": 14})
        self.assertEqual(r.status_code, 422)

    def test_days_capped_at_30(self):
        r = client.get(
            "/api/v1/forecasts",
            params={"commodity": "Ajwan", "mandi": "Pohari", "days": 31},
        )
        self.assertEqual(r.status_code, 422)


class FuturesContract(unittest.TestCase):
    def test_commodity_required(self):
        """The futures page deeplinks ?commodity=X; a bare call must 422."""
        r = client.get("/api/v1/futures")
        self.assertEqual(r.status_code, 422)

    def test_unknown_commodity_is_clean_404(self):
        r = client.get("/api/v1/futures", params={"commodity": "NO-SUCH-COMMODITY-XYZ"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("NOT_FOUND", r.json()["detail"])

    def test_real_commodity_returns_contracts(self):
        """A commodity with stored futures rows returns the contract strip."""
        with client as c:
            from app.db import connect

            with connect() as conn, conn.cursor() as cur:
                cur.execute("SELECT DISTINCT commodity FROM futures_prices LIMIT 1")
                row = cur.fetchone()
            self.assertIsNotNone(row, "futures_prices table is empty")
            commodity = row[0]
            r = c.get("/api/v1/futures", params={"commodity": commodity})
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["commodity"], commodity)
            self.assertIsInstance(body["contracts"], list)


class AccuracyContract(unittest.TestCase):
    def test_accuracy_always_200_with_shape(self):
        """The accuracy page renders the empty state on this shape."""
        r = client.get("/api/v1/forecasts/accuracy", params={"commodity": "NO-SUCH-COMMODITY-XYZ"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        for key in ("commodity", "mape_last_30d", "per_mandi"):
            self.assertIn(key, body)
        self.assertEqual(body["per_mandi"], [])
