"""FPI-002 phase B tests: per-horizon accuracy + retention.

The horizon backtest and retention archive run against the live dev DB
(same pattern as test_accuracy_gates). Pure-logic parts (bucketing) run
offline.
"""
import os
import unittest

from app import config
from app.forecasting import engine

import pytest


def _connect():
    import psycopg
    return psycopg.connect(config.DATABASE_URL)


class TestHorizonConfig(unittest.TestCase):
    def test_fpi_horizon_days_within_contract_cap(self):
        self.assertGreaterEqual(config.FPI_HORIZON_DAYS, 1)
        self.assertLessEqual(config.FPI_HORIZON_DAYS, 30)

    def test_default_is_seven(self):
        self.assertEqual(int(os.environ.get("FPI_HORIZON_DAYS", "7")), 7)


@pytest.mark.live
class TestRetentionScript(unittest.TestCase):
    def test_dry_run_moves_nothing(self):
        from scripts.retention import run
        conn = _connect()
        try:
            out = run(conn, keep_days=60, dry_run=True)
            self.assertTrue(out["dry_run"])
            self.assertEqual(out["archived"], 0)
        finally:
            conn.close()


@pytest.mark.live
class TestRunDailyHorizon(unittest.TestCase):
    def test_run_daily_honours_horizon_argument(self):
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT commodity, mandi FROM model_selection WHERE mape <= 0.12 LIMIT 1")
                pair = cur.fetchone()
            self.assertIsNotNone(pair, "model_selection has no gate-passing pairs")
            out = engine.run_daily(conn, horizon=14, pairs=[pair])
            self.assertEqual(out["horizon_days"], 14)
            self.assertEqual(out["pairs_forecast"], 1)
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT count(*), max(horizon_days) FROM price_forecasts
                       WHERE commodity = %s AND mandi = %s
                         AND generated_at >= now() - interval '2 minutes'""",
                    pair)
                n, max_h = cur.fetchone()
            self.assertGreater(n, 0)
            self.assertEqual(max_h, 14)
        finally:
            conn.rollback()
            conn.close()


@pytest.mark.live
class TestRunDailyGate(unittest.TestCase):
    """FPI-003: pairs with no backtest row are not served as if they passed."""

    def test_run_daily_skips_pair_without_backtest(self):
        import datetime as dt

        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute("""DELETE FROM market_intel.mandi_prices
                               WHERE commodity_name = 'TestC'
                                 AND market_name = 'TestM'""")
                cur.execute("""DELETE FROM price_forecasts
                               WHERE commodity = 'TestC' AND mandi = 'TestM'""")
                for i in range(40):
                    cur.execute(
                        """INSERT INTO market_intel.mandi_prices
                               (commodity_name, market_name, state_name,
                                arrival_date, modal_price)
                           VALUES ('TestC', 'TestM', 'TestState', %s, %s)""",
                        (dt.date(2026, 10, 1) + dt.timedelta(days=i), 100 + i % 5))
            out = engine.run_daily(conn, horizon=7, pairs=[("TestC", "TestM")])
            self.assertEqual(out["pairs_ungated_skipped"], 1)
            self.assertEqual(out["pairs_forecast"], 0)
            with conn.cursor() as cur:
                cur.execute("""SELECT count(*) FROM price_forecasts
                               WHERE commodity = 'TestC' AND mandi = 'TestM'""")
                self.assertEqual(cur.fetchone()[0], 0)
            # Opt-in: explicitly serving an untested pair keeps accuracy NULL.
            os.environ["FPI_SERVE_UNGATED"] = "1"
            try:
                out = engine.run_daily(conn, horizon=7, pairs=[("TestC", "TestM")])
                self.assertEqual(out["pairs_forecast"], 1)
                with conn.cursor() as cur:
                    cur.execute("""SELECT historical_accuracy FROM price_forecasts
                                   WHERE commodity = 'TestC' AND mandi = 'TestM' LIMIT 1""")
                    self.assertIsNone(cur.fetchone()[0],
                                      "ungated pair must not inherit a fallback MAPE")
            finally:
                os.environ.pop("FPI_SERVE_UNGATED", None)
        finally:
            conn.rollback()
            conn.close()


@pytest.mark.live
class TestDataHealth(unittest.TestCase):
    """FPI-003: job_alerts + data_health alerting (offline-compatible)."""

    def test_alert_row_and_health_flags(self):
        import datetime as dt

        from app.health import alert, data_health
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute("""DELETE FROM market_intel.mandi_prices
                               WHERE commodity_name = 'TestC'
                                 AND market_name = 'TestM'""")
                cur.execute("""INSERT INTO market_intel.mandi_prices
                               (commodity_name, market_name, state_name,
                                arrival_date, modal_price)
                               VALUES ('TestC', 'TestM', 'TestState', %s, 100)""",
                            (dt.date.today(),))
                cur.execute("""INSERT INTO market_intel.mandi_prices
                               (commodity_name, market_name, state_name,
                                arrival_date, modal_price)
                               VALUES ('TestC', 'TestM', 'TestState', %s, 100)""",
                            (dt.date.today() - dt.timedelta(days=40),))
            alert(conn, "unit_test", "synthetic alert")
            h = data_health(conn, commodity="TestC", mandi="TestM")
            self.assertFalse(h["stale"], "one fresh row is not stale")
            self.assertGreaterEqual(h["max_gap_days"], 39, "40-day hole must be seen")
            self.assertTrue(h["gap_alert"])
            with conn.cursor() as cur:
                cur.execute("""SELECT count(*) FROM job_alerts
                               WHERE job = 'unit_test'""")
                self.assertGreaterEqual(cur.fetchone()[0], 1)
        finally:
            conn.rollback()
            conn.close()


class TestAlertDedupe(unittest.TestCase):
    """FPI-003 follow-up: a 15-minute healthcheck must not re-log the same
    warning all day, but must never swallow a different one."""

    def test_identical_alert_is_suppressed_inside_the_window(self):
        from app.health import alert

        conn = _connect()
        try:
            msg = "synthetic dedupe check"
            self.assertTrue(alert(conn, "unit_test_dedupe", msg, dedupe_hours=12))
            self.assertFalse(alert(conn, "unit_test_dedupe", msg, dedupe_hours=12),
                             "the same alert inside the window must be suppressed")
            self.assertTrue(alert(conn, "unit_test_dedupe", msg, dedupe_hours=0),
                            "dedupe_hours=0 must disable suppression")
            self.assertTrue(alert(conn, "unit_test_dedupe", msg + " (2)",
                                  dedupe_hours=12),
                            "a different message is a different alert")
            with conn.cursor() as cur:
                cur.execute("""SELECT count(*) FROM job_alerts
                               WHERE job = 'unit_test_dedupe'""")
                self.assertEqual(cur.fetchone()[0], 3)
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
