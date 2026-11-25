"""FPI-002 phase C: /api/v1/crop-view contract tests (ticket §3.6).

Runs against the live dev DB via TestClient, same pattern as
test_dashboard_contract.py. Confidence-label unit tests run offline.
"""
import os
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.crop_view import confidence_label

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
            cur.execute(
                """SELECT commodity FROM mandi_prices
                   WHERE arrival_date >= current_date - 7
                   GROUP BY commodity ORDER BY count(*) DESC LIMIT 1""")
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


class TestCropViewHappyPath(unittest.TestCase):
    def test_happy_path_shape(self):
        commodity = _a_commodity()
        self.assertIsNotNone(commodity, "no fresh data in dev DB")
        r = _client().get("/api/v1/crop-view", params={
            "commodity": commodity, "days": 7,
            "state": "Andhra Pradesh"})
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
        r = _client().get("/api/v1/crop-view",
                          params={"commodity": commodity, "days": 30,
                                  "state": "Andhra Pradesh"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreater(len(r.json()["nearby"]), 0,
                           "expected reportable mandis for a fresh commodity")
        for entry in r.json()["nearby"]:
            self.assertLessEqual(len(entry["forecast"]["rows"]), 30)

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
