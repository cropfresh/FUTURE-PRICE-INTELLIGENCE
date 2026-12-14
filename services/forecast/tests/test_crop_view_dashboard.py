"""FPI-002 phase D: dashboard crop-view page contract checks.

The dashboard is a Next.js app; these tests verify the API side it depends on
(geo cascade + crop-view) keeps the contracts the page code assumes:
proxy paths, response keys, and the labels rendered by CropViewClient.jsx.
"""
import os
import unittest

os.environ.setdefault(
    "DATABASE_URL",
    "postgres://cropfresh:cropfresh-dev-only@localhost:5433/market_intel")

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

import pytest  # noqa: E402

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

client = TestClient(app)


class TestCropViewDashboardContract(unittest.TestCase):
    def test_cascade_states_shape(self):
        r = client.get("/api/v1/geo/cascade")
        self.assertEqual(r.status_code, 200)
        states = r.json()["states"]
        self.assertGreater(len(states), 0)
        for s in states:
            self.assertIn("state", s)
            self.assertIn("mandis", s)

    def test_cascade_districts_shape(self):
        states = client.get("/api/v1/geo/cascade").json()["states"]
        state = states[0]["state"]
        r = client.get("/api/v1/geo/cascade", params={"state": state})
        self.assertEqual(r.status_code, 200)
        for d in r.json()["districts"]:
            self.assertIn("district", d)
            self.assertIn("mandis", d)

    def test_cascade_mandis_have_lat_lon(self):
        states = client.get("/api/v1/geo/cascade").json()["states"]
        self.assertGreater(len(states), 0, "mandi_geo has no states")
        state = next(s["state"] for s in states if s["mandis"] > 0)
        districts = client.get("/api/v1/geo/cascade",
                               params={"state": state}).json()["districts"]
        district = next(d["district"] for d in districts if d["mandis"] > 0)
        r = client.get("/api/v1/geo/cascade",
                       params={"state": state, "district": district})
        self.assertEqual(r.status_code, 200)
        mandis = r.json()["mandis"]
        self.assertGreater(len(mandis), 0,
                           f"district '{district}' ({state}) returned no mandis")
        for m in mandis:
            self.assertIn("mandi", m)
            self.assertIn("lat", m)
            self.assertIn("lon", m)

    def test_crop_view_keys_for_page(self):
        r = client.get("/api/v1/crop-view",
                       params={"commodity": "Tomato", "days": 7,
                               "state": "Andhra Pradesh"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        for key in ("commodity", "as_of", "days_requested", "nearby",
                    "no_data", "gated", "data_currency"):
            self.assertIn(key, body)
        self.assertIn("stale", body["data_currency"])
        for e in body["nearby"]:
            self.assertIn("rank", e)
            self.assertIn("mandi", e)
            self.assertIn("rate", e)
            self.assertIn("modal_price", e["rate"])
            self.assertIn("arrival_date", e["rate"])
            self.assertIn("stale", e["rate"])
            self.assertIn("forecast", e)
            self.assertIn("confidence", e["forecast"])
            self.assertIn("label", e["forecast"]["confidence"])
            self.assertIn("shown", e["forecast"])
            self.assertIn("hidden_reason", e["forecast"])

    def test_crop_view_origin_keys_for_page(self):
        import psycopg
        conn = psycopg.connect(os.environ["DATABASE_URL"])
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT lat, lon FROM mandi_geo LIMIT 1")
                lat, lon = cur.fetchone()
        finally:
            conn.close()
        r = client.get("/api/v1/crop-view",
                       params={"commodity": "Tomato", "days": 7,
                               "lat": float(lat), "lon": float(lon),
                               "radius_km": 500})
        self.assertEqual(r.status_code, 200, r.text)
        for e in r.json()["nearby"]:
            for key in ("distance_km", "transport_cost", "net_price"):
                self.assertIn(key, e)

    def test_confidence_labels_from_backtest_only(self):
        r = client.get("/api/v1/crop-view",
                       params={"commodity": "Tomato", "days": 21,
                               "state": "Andhra Pradesh"})
        self.assertEqual(r.status_code, 200)
        for e in r.json()["nearby"]:
            self.assertEqual(e["forecast"]["confidence"]["label"],
                             "not yet measured")
            self.assertIsNone(e["forecast"]["confidence"]["mape_pct"])


if __name__ == "__main__":
    unittest.main()
