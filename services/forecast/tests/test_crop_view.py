"""FPI-002 phase C: /api/v1/crop-view contract tests (ticket §3.6).

Runs against the live dev DB via TestClient, same pattern as
test_dashboard_contract.py. Confidence-label unit tests run offline.
"""
import os
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.crop_view import confidence_label

import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

DATABASE_URL_ENV = {
    "DATABASE_URL": os.environ.get(
        "DATABASE_URL",
        "postgres://cropfresh:cropfresh-dev-only@localhost:5433/market_intel"),
}


def _client():
    return TestClient(app)


def _a_commodity():
    import psycopg
    conn = psycopg.connect(os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"]))
    try:
        with conn.cursor() as cur:
            # A reportable commodity needs all five the crop view requires:
            # fresh arrivals, enough reporting days in the lookback window,
            # geo coordinates, a stored forecast, and a passing held-out gate
            # — the same bar the view applies.
            cur.execute(
                """WITH days AS (
                       SELECT commodity_name AS commodity, market_name AS mandi,
                              count(DISTINCT arrival_date) AS n
                       FROM market_intel.mandi_prices
                       WHERE arrival_date > current_date - 30
                         AND arrival_date <= current_date
                         AND modal_price > 0
                       GROUP BY 1, 2
                   ), totals AS (
                       SELECT commodity_name AS commodity,
                              count(DISTINCT arrival_date) AS total
                       FROM market_intel.mandi_prices
                       WHERE arrival_date > current_date - 30
                         AND arrival_date <= current_date
                         AND modal_price > 0
                       GROUP BY 1
                   )
                   SELECT f.commodity, count(DISTINCT f.mandi) AS n
                   FROM price_forecasts f
                   JOIN mandi_geo g ON g.mandi = f.mandi
                   JOIN market_intel.mandi_prices p
                     ON p.commodity_name = f.commodity AND p.market_name = f.mandi
                    AND p.arrival_date >= current_date - 7 AND p.modal_price > 0
                   JOIN model_selection ms
                     ON ms.commodity = f.commodity AND ms.mandi = f.mandi
                    AND ms.holdout_mape IS NOT NULL AND ms.holdout_mape <= 0.12
                   JOIN days d
                     ON d.commodity = f.commodity AND d.mandi = f.mandi
                   JOIN totals t ON t.commodity = f.commodity
                   WHERE f.generated_at::date >= (
                       SELECT max(arrival_date) FROM market_intel.mandi_prices
                       WHERE commodity_name = f.commodity)
                     AND d.n >= least(2, t.total)
                   GROUP BY f.commodity ORDER BY n DESC LIMIT 1""")
            row = cur.fetchone()
            if row:
                return row[0]
            # Fallback: fresh+geo+forecast only (pre-backtest db).
            cur.execute(
                """SELECT f.commodity FROM price_forecasts f
                   JOIN mandi_geo g ON g.mandi = f.mandi
                   JOIN market_intel.mandi_prices p
                     ON p.commodity_name = f.commodity AND p.market_name = f.mandi
                    AND p.arrival_date >= current_date - 7 AND p.modal_price > 0
                   GROUP BY f.commodity
                   ORDER BY count(DISTINCT f.mandi) DESC
                   LIMIT 1""")
            row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


class TestConfidenceLabels(unittest.TestCase):
    """Offline: the label bands of ticket §3.4."""

    def test_bands(self):
        self.assertEqual(confidence_label(7, 0.04)["label"], "high")
        self.assertEqual(confidence_label(7, 0.06)["label"], "medium")
        self.assertEqual(confidence_label(7, 0.10)["label"], "low")

    def test_gate(self):
        self.assertEqual(confidence_label(7, 0.13)["label"], "gated")

    def test_no_backtest(self):
        self.assertEqual(confidence_label(7, None)["label"], "not yet measured")

    def test_beyond_14_days_not_measured(self):
        for d in (15, 21, 30):
            self.assertEqual(confidence_label(d, 0.03)["label"], "not yet measured")


class TestCropViewValidation(unittest.TestCase):
    def test_commodity_required(self):
        r = _client().get("/api/v1/crop-view")
        self.assertEqual(r.status_code, 422)

    def test_lat_without_lon(self):
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": "Tomato", "lat": 13.2})
        self.assertEqual(r.status_code, 422)
        self.assertIn("VALIDATION_ERROR", r.json()["detail"])

    def test_days_out_of_range(self):
        for days in (0, 31):
            r = _client().get("/api/v1/crop-view",
                              params={"commodity": "Tomato", "days": days})
            self.assertEqual(r.status_code, 422)

    def test_radius_over_500(self):
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": "Tomato", "lat": 13.2,
                                  "lon": 78.9, "radius_km": 501})
        self.assertEqual(r.status_code, 422)

    def test_unknown_commodity_404(self):
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": "No Such Crop XYZ"})
        self.assertEqual(r.status_code, 404)
        self.assertIn("NOT_FOUND", r.json()["detail"])

    def test_no_location_and_no_filter(self):
        r = _client().get("/api/v1/crop-view", params={"commodity": "Tomato"})
        # no origin and no state/district filter -> 422 by design
        self.assertEqual(r.status_code, 422)


def _a_state(commodity):
    """State with the most REPORTABLE (forecasted + gate-passing) pairs,
    the same bar the crop view applies before it serves a mandi."""
    import psycopg
    conn = psycopg.connect(os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"]))
    try:
        with conn.cursor() as cur:
            cur.execute(
                """WITH days AS (
                       SELECT commodity_name AS commodity, market_name AS mandi,
                              max(state_name) AS state,
                              count(DISTINCT arrival_date) AS n
                       FROM market_intel.mandi_prices
                       WHERE arrival_date > current_date - 30
                         AND arrival_date <= current_date
                         AND modal_price > 0
                       GROUP BY 1, 2
                   ), totals AS (
                       SELECT commodity_name AS commodity,
                              count(DISTINCT arrival_date) AS total
                       FROM market_intel.mandi_prices
                       WHERE arrival_date > current_date - 30
                         AND arrival_date <= current_date
                         AND modal_price > 0
                       GROUP BY 1
                   )
                   SELECT d.state, count(*) AS n
                   FROM price_forecasts f
                   JOIN mandi_geo g ON g.mandi = f.mandi
                   JOIN model_selection ms ON ms.commodity = f.commodity
                        AND ms.mandi = f.mandi
                   JOIN days d
                     ON d.commodity = f.commodity AND d.mandi = f.mandi
                   JOIN totals t ON t.commodity = f.commodity
                   WHERE f.commodity = %s
                     AND ms.holdout_mape IS NOT NULL
                     AND ms.holdout_mape <= 0.12
                     AND f.generated_at >= (
                         SELECT max(arrival_date) FROM market_intel.mandi_prices
                         WHERE commodity_name = f.commodity)
                     AND d.n >= least(2, t.total)
                   GROUP BY d.state ORDER BY n DESC LIMIT 1""", (commodity,))
            row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


class TestCropViewHappyPath(unittest.TestCase):
    def test_happy_path_shape(self):
        commodity = _a_commodity()
        self.assertIsNotNone(commodity, "no fresh data in dev DB")
        state = _a_state(commodity)
        self.assertIsNotNone(state, "no geo-located forecast for any fresh commodity")
        r = _client().get("/api/v1/crop-view", params={
            "commodity": commodity, "days": 7,
            "state": state})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        for key in ("commodity", "as_of", "days_requested", "nearby",
                    "no_data", "gated", "data_currency"):
            self.assertIn(key, body)
        self.assertLessEqual(len(body["nearby"]),
                             25)  # payload cap for low bandwidth
        self.assertGreater(len(body["nearby"]), 0,
                           "expected reportable mandis for a fresh commodity")
        for entry in body["nearby"]:
            self.assertIn("rate", entry)
            self.assertIn("arrival_date", entry["rate"])
            self.assertIn("stale", entry["rate"])
            self.assertIn("forecast", entry)
            rows = entry["forecast"]["rows"]
            self.assertLessEqual(len(rows), 7)
            self.assertGreaterEqual(entry["rank"], 1)
        # forecasts never exceed the requested horizon
        self.assertEqual(body["days_requested"], 7)

    def test_days_30_rows_capped(self):
        commodity = _a_commodity()
        self.assertIsNotNone(commodity, "no fresh data in dev DB")
        state = _a_state(commodity)
        self.assertIsNotNone(state, "no geo-located forecast for any fresh commodity")
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": commodity, "days": 30,
                                  "state": state})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreater(len(r.json()["nearby"]), 0,
                           "expected reportable mandis for a fresh commodity")
        for entry in r.json()["nearby"]:
            self.assertLessEqual(len(entry["forecast"]["rows"]), 30)

    def test_cap_applies_after_the_forecast_gate(self):
        # Candidates are gated first and capped afterwards: capping the
        # candidate list at 25 on price alone returned 0 nearby for a state
        # whose reportable mandis ranked below that (Onion/Tamil Nadu,
        # 2026-12-13).
        commodity = _a_commodity()
        state = _a_state(commodity)
        self.assertIsNotNone(state)
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": commodity, "days": 7,
                                  "state": state})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertGreater(len(body["nearby"]), 0,
                           "the price cap must not drop reportable mandis")
        self.assertLessEqual(len(body["nearby"]), 25)
        self.assertLessEqual(len(body["gated"]), 25)
        ranks = [e["rank"] for e in body["nearby"]]
        self.assertEqual(ranks, list(range(1, len(ranks) + 1)))

    def test_origin_mode_net_prices(self):
        import psycopg
        commodity = _a_commodity()
        self.assertIsNotNone(commodity, "no fresh data in dev DB")
        conn = psycopg.connect(os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"]))
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT mandi, lat, lon FROM mandi_geo LIMIT 1")
                row = cur.fetchone()
            self.assertIsNotNone(row, "mandi_geo is empty")
            r = _client().get("/api/v1/crop-view", params={
                "commodity": commodity, "lat": float(row[1]),
                "lon": float(row[2]), "radius_km": 500})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertIsNotNone(body["origin"])
            for entry in body["nearby"]:
                self.assertIn("net_price", entry)
                self.assertIn("distance_km", entry)
        finally:
            conn.close()

    def test_stale_scope_and_empty_notice(self):
        """Regression (2026-11-26): Tomato+Karnataka rendered a bare
        "No reportable mandis" — data_currency showed the commodity's global
        freshest market (stale=false) while the selection's own arrivals had
        stopped. Staleness must be judged on the selection's scope, and an
        empty view must carry a notice saying since when the feed went quiet."""
        import datetime as dt

        import psycopg
        conn = psycopg.connect(os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"]))
        try:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT c.commodity, c.state, c.latest, g.latest
                    FROM (SELECT commodity, state, max(arrival_date) latest
                          FROM mandi_prices GROUP BY 1, 2) c
                    JOIN (SELECT commodity, max(arrival_date) latest
                          FROM mandi_prices GROUP BY 1) g USING (commodity)
                    WHERE c.latest < g.latest
                    ORDER BY c.latest, c.commodity LIMIT 1""")
                row = cur.fetchone()
            self.assertIsNotNone(
                row, "no state lags its commodity's freshest market")
            commodity, state, sel_latest, global_latest = row
            r = _client().get("/api/v1/crop-view", params={
                "commodity": commodity, "state": state, "days": 7})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            cur_out = body["data_currency"]
            self.assertEqual(cur_out["latest_arrival"], sel_latest.isoformat(),
                             "staleness must use the selection's own latest "
                             "arrival, not the commodity's global max")
            self.assertEqual(cur_out["commodity_latest_arrival"],
                             global_latest.isoformat())
            self.assertTrue(cur_out["stale"],
                            "a selection the feed stopped covering is stale")
            self.assertEqual(cur_out["days_behind"],
                             (dt.date.today() - sel_latest).days)
            if not body["nearby"]:
                self.assertIn("notice", body,
                              "an empty crop view must explain itself")
                self.assertIn(sel_latest.isoformat(), body["notice"])
        finally:
            conn.close()

    def test_tomato_karnataka_empty_has_notice(self):
        """The user-reported case: whatever the data state, an empty
        Tomato+Karnataka view is never silent."""
        r = _client().get("/api/v1/crop-view", params={
            "commodity": "Tomato", "state": "Karnataka", "days": 7})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        if not body["nearby"]:
            self.assertIn("notice", body)
            self.assertTrue(body["notice"].strip())


class TestForecastBlockFailClosed(unittest.TestCase):
    """FPI-003: forecasts without a held-out backtest score are hidden."""

    def test_no_holdout_score_hides_forecast(self):
        import datetime as dt

        import psycopg

        from app.crop_view import _forecast_block
        conn = psycopg.connect(os.environ.get("DATABASE_URL", DATABASE_URL_ENV["DATABASE_URL"]))
        try:
            with conn.cursor() as cur:
                cur.execute("""DELETE FROM price_forecasts
                               WHERE commodity = 'TestC' AND mandi = 'TestM'""")
                for i in (1, 2):
                    cur.execute(
                        """INSERT INTO price_forecasts (commodity, mandi,
                               forecast_for_date, horizon_days, forecast_price,
                               ci_low, ci_high, model, model_version,
                               historical_accuracy, generated_at, stale)
                           VALUES ('TestC', 'TestM', %s, %s, 100, 90, 110,
                                   'holt-winters', 'test', NULL, now(), false)""",
                        (dt.date.today() + dt.timedelta(days=i), i))
            block = _forecast_block(conn, "TestC", "TestM", dt.date.today(), 7)
            self.assertFalse(block["shown"], "untested pair must not be shown")
            self.assertEqual(block["hidden_reason"],
                             "no held-out backtest score for this pair")
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
