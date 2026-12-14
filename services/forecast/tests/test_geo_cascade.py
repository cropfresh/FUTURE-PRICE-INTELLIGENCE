"""FPI-002 Phase A — contract tests for GET /api/v1/geo/cascade.

Exercises the REAL app against the REAL mandi_geo table (DATABASE_URL,
port 5433 in dev) — no stubs. Locks the cascade contract the crop-view
location picker will depend on:

  no params            → states[] only
  ?state=Karnataka     → districts[] of that state
  ?state=&district=    → mandis[] (with lat/lon) of that district
  unknown state        → 404 NOT_FOUND
  unknown district     → 404 NOT_FOUND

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


class GeoCascadeStates(unittest.TestCase):
    def test_no_params_returns_all_states(self):
        r = client.get("/api/v1/geo/cascade")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertIsInstance(body["states"], list)
        self.assertEqual(body["districts"], [])
        self.assertEqual(body["mandis"], [])
        if body["states"]:
            first = body["states"][0]
            for key in ("state", "mandis"):
                self.assertIn(key, first)
            states = [s["state"] for s in body["states"]]
            self.assertEqual(states, sorted(states))
            # mandi_geo holds 25 states as of 2026-11-20; lock a floor
            self.assertGreaterEqual(len(states), 20)


class GeoCascadeDistricts(unittest.TestCase):
    def test_state_param_returns_districts_for_that_state(self):
        states = client.get("/api/v1/geo/cascade").json()["states"]
        self.assertTrue(states, "mandi_geo must have at least one state")
        state = states[0]["state"]
        r = client.get("/api/v1/geo/cascade", params={"state": state})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["states"], [])
        self.assertEqual(body["mandis"], [])
        self.assertIsInstance(body["districts"], list)
        self.assertGreater(len(body["districts"]), 0)
        for d in body["districts"]:
            self.assertIn("district", d)
            self.assertIn("mandis", d)
            self.assertGreaterEqual(d["mandis"], 1)

    def test_unknown_state_returns_404_with_reason(self):
        r = client.get("/api/v1/geo/cascade", params={"state": "No Such State 99999"})
        self.assertEqual(r.status_code, 404)
        # codebase convention: HTTPException detail string, e.g.
        # {"detail": "NOT_FOUND: state '...' is not in mandi_geo"}
        self.assertIn("NOT_FOUND", r.json()["detail"])


class GeoCascadeMandis(unittest.TestCase):
    def test_state_and_district_return_mandis_with_latlon(self):
        states = client.get("/api/v1/geo/cascade").json()["states"]
        self.assertTrue(states)
        state = states[0]["state"]
        districts = client.get(
            "/api/v1/geo/cascade", params={"state": state}
        ).json()["districts"]
        self.assertTrue(districts)
        district = districts[0]["district"]
        r = client.get(
            "/api/v1/geo/cascade", params={"state": state, "district": district}
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["states"], [])
        self.assertEqual(body["districts"], [])
        self.assertIsInstance(body["mandis"], list)
        self.assertGreater(len(body["mandis"]), 0)
        for m in body["mandis"]:
            self.assertIn("mandi", m)
            self.assertIn("lat", m)
            self.assertIn("lon", m)
            self.assertIsNotNone(m["lat"])
            self.assertIsNotNone(m["lon"])
        names = [m["mandi"] for m in body["mandis"]]
        self.assertEqual(names, sorted(names))

    def test_unknown_district_returns_404_with_reason(self):
        r = client.get(
            "/api/v1/geo/cascade",
            params={"state": "Karnataka", "district": "No Such District 99999"},
        )
        self.assertEqual(r.status_code, 404)
        self.assertIn("NOT_FOUND", r.json()["detail"])
