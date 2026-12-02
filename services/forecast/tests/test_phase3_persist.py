"""Phase 3 persistence tests against the real dev DB (port 5433).

Writes only into the backtests schema under a ZZPhase3 run tag (deleted in
teardown); reads commodity/state ids from the real Phase 1 masters so the
FKs are exercised. Safe to run while the feature rebuild holds other locks.
"""

import os
import unittest
import uuid

from app.db import connect
from baselines import backtest, persist, models

TAG = "ZZPhase3-" + uuid.uuid4().hex[:12]


class PersistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._conn_ctx = connect()
        cls.conn = cls._conn_ctx.__enter__()
        persist.ensure_schema(cls.conn)
        (cls.commodity_id,) = cls.conn.execute(
            """SELECT commodity_id FROM public.commodity_master
               WHERE commodity_name ILIKE '%ragi%' LIMIT 1""").fetchone()
        (cls.state_id,) = cls.conn.execute(
            """SELECT state_id FROM public.state_master
               WHERE state_name = 'Karnataka'""").fetchone()
        cls.run_id = persist.write_run(
            cls.conn, run_tag=TAG,
            config={"feature_version": "v2", "test": True})
        cls.series = daily_series()
        cls.predictions, cls.stats = backtest.run_series(
            cls.series, grain="state", commodity_id=cls.commodity_id,
            state_id=cls.state_id)
        persist.write_predictions(cls.conn, cls.run_id, cls.predictions)
        cls.metric_rows = persist.stats_to_rows(
            cls.stats, grain="state", commodity_id=cls.commodity_id,
            state_id=cls.state_id)
        persist.write_metrics(cls.conn, cls.run_id, cls.metric_rows)

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute(
            "DELETE FROM backtests.backtest_runs WHERE run_tag = %s", (TAG,))
        cls._conn_ctx.__exit__(None, None, None)

    def _counts(self):
        row = self.conn.execute(
            """SELECT
                 (SELECT count(*) FROM backtests.baseline_predictions
                   WHERE run_id = %(r)s),
                 (SELECT count(*) FROM backtests.baseline_metrics
                   WHERE run_id = %(r)s)""",
            {"r": self.run_id}).fetchone()
        return row

    def test_run_tag_idempotent_same_run_id(self):
        again = persist.write_run(self.conn, run_tag=TAG,
                                  config={"feature_version": "v2"})
        self.assertEqual(again, self.run_id)
        (n,) = self.conn.execute(
            "SELECT count(*) FROM backtests.backtest_runs WHERE run_tag = %s",
            (TAG,)).fetchone()
        self.assertEqual(n, 1)

    def test_predictions_and_metrics_written(self):
        n_preds, n_metrics = self._counts()
        self.assertEqual(n_preds, len(self.predictions))
        self.assertEqual(n_metrics, len(self.metric_rows))
        self.assertGreater(n_preds, 0)

    def test_metrics_match_in_memory_stats(self):
        row = self.conn.execute(
            """SELECT n_points, mae, wape, approved
               FROM backtests.baseline_metrics
               WHERE run_id = %s AND model = 'naive' AND horizon_days = 1""",
            (self.run_id,)).fetchone()
        expected = self.stats[("naive", 1)]
        self.assertEqual(row[0], expected["n_points"])
        self.assertAlmostEqual(row[1], expected["mae"], places=9)
        self.assertAlmostEqual(row[2], expected["wape"], places=9)
        self.assertEqual(row[3], expected["approved"])

    def test_rewrite_is_upsert_not_duplicate(self):
        persist.write_predictions(self.conn, self.run_id, self.predictions)
        persist.write_metrics(self.conn, self.run_id, self.metric_rows)
        n_preds, n_metrics = self._counts()
        self.assertEqual(n_preds, len(self.predictions))
        self.assertEqual(n_metrics, len(self.metric_rows))

    def test_leaderboard_view_roundtrip(self):
        rows = self.conn.execute(
            """SELECT model, horizon_days, mae_rank, verdict
               FROM backtests.v_baseline_leaderboard WHERE run_id = %s
               ORDER BY horizon_days, mae_rank""",
            (self.run_id,)).fetchall()
        self.assertEqual(len(rows), len(self.metric_rows))
        for model, horizon, rank, verdict in rows:
            self.assertIn(model, models.MODELS)
            self.assertIn(horizon, backtest.HORIZONS)
            self.assertGreaterEqual(rank, 1)
            self.assertIn(verdict, ("approve", "reject"))

    def test_cascade_delete_cleans_children(self):
        tag2 = TAG + "-casc"
        rid = persist.write_run(self.conn, run_tag=tag2,
                                config={"feature_version": "v2", "t": 1})
        self.conn.execute(
            """INSERT INTO backtests.baseline_metrics
                   (run_id, model, grain, commodity_id, state_id, mandi_id,
                    horizon_days, n_points, approved)
               VALUES (%s, 'naive', 'state', %s, %s, 0, 1, 1, false)""",
            (rid, self.commodity_id, self.state_id))
        self.conn.execute(
            "DELETE FROM backtests.backtest_runs WHERE run_tag = %s", (tag2,))
        (n,) = self.conn.execute(
            "SELECT count(*) FROM backtests.baseline_metrics WHERE run_id = %s",
            (rid,)).fetchone()
        self.assertEqual(n, 0)


def daily_series():
    """Deterministic 200-day sawtooth series with known backtest output."""
    import datetime as dt
    start = dt.date(2025, 1, 1)
    return [(start + dt.timedelta(days=i), 100.0 + (i % 7) * 2.0)
            for i in range(200)]


if __name__ == "__main__":
    unittest.main()
