"""Phase 3 persistence tests against the real dev DB (port 5433).

Writes only into the backtests schema under a ZZPhase3 run tag (deleted in
teardown); reads commodity/state ids from the real Phase 1 masters so the
FKs are exercised. Safe to run while the feature rebuild holds other locks.
"""

import datetime as dt
import os
import unittest
import uuid

from app.db import connect
from app.forecasting import bands, selection, serve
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


BAND_ORIGIN = dt.date(2026, 1, 10)


def _band_forecast(commodity_id, state_id, district_id, mandi_id, p10, p50,
                   p90, *, horizon=7, origin=BAND_ORIGIN, name=""):
    return {
        "served": True, "commodity_id": commodity_id, "state_id": state_id,
        "district_id": district_id, "mandi_id": mandi_id,
        "horizon_days": horizon, "origin_date": origin,
        "target_date": origin + dt.timedelta(days=horizon),
        "p10": p10, "p50": p50, "p90": p90, "name": name,
    }


class HorizonForecastWriteTests(unittest.TestCase):
    """Story 3.2: ordered bands written and read back under a ZZPhase3 tag."""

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
        cls.tag = TAG + "-bands"
        cls.skew_tag = TAG + "-skew"
        cls.run_id = persist.write_run(
            cls.conn, run_tag=cls.tag,
            config={"feature_version": "v2", "test": True})
        cls.skew_run_id = persist.write_run(
            cls.conn, run_tag=cls.skew_tag,
            config={"feature_version": "v2", "test": True, "skew": True})
        cls.forecasts = [
            _band_forecast(cls.commodity_id, cls.state_id, 501, 0,
                           190.0, 222.0, 250.0, name="Ragi district 501"),
            _band_forecast(cls.commodity_id, cls.state_id, 501, 9001,
                           95.0, 110.0, 130.0, name="mandi 9001"),
            _band_forecast(cls.commodity_id, cls.state_id, 501, 9002,
                           98.0, 112.0, 128.0, name="mandi 9002"),
        ]
        serve.write_forecasts(cls.conn, cls.run_id, cls.forecasts)
        cls.skewed = [
            _band_forecast(cls.commodity_id, cls.state_id, 502, 0,
                           170.0, 200.0, 235.0, name="Ragi district 502"),
            _band_forecast(cls.commodity_id, cls.state_id, 502, 9003,
                           95.0, 110.0, 130.0, name="mandi 9003"),
            _band_forecast(cls.commodity_id, cls.state_id, 502, 9004,
                           98.0, 112.0, 128.0, name="mandi 9004"),
        ]
        serve.write_forecasts(cls.conn, cls.skew_run_id, cls.skewed)

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute(
            """DELETE FROM backtests.backtest_runs
                WHERE run_tag = ANY(%s)""", ([cls.tag, cls.skew_tag],))
        cls._conn_ctx.__exit__(None, None, None)

    def test_every_served_pair_carries_ordered_band(self):
        rows = serve.load_forecasts(self.conn, self.run_id)
        self.assertEqual(len(rows), len(self.forecasts))
        for row in rows:
            self.assertIsNotNone(row["p10"])
            self.assertIsNotNone(row["p50"])
            self.assertIsNotNone(row["p90"])
            self.assertLessEqual(row["p10"], row["p50"])
            self.assertLessEqual(row["p50"], row["p90"])

    def test_rewrite_is_upsert_not_duplicate(self):
        serve.write_forecasts(self.conn, self.run_id, self.forecasts)
        rows = serve.load_forecasts(self.conn, self.run_id)
        self.assertEqual(len(rows), len(self.forecasts))

    def test_crossed_band_refused_and_not_written(self):
        bad = _band_forecast(self.commodity_id, self.state_id, 501, 9003,
                             150.0, 120.0, 180.0)
        with self.assertRaises(bands.QuantileOrderError):
            serve.write_forecasts(self.conn, self.run_id, [bad])
        rows = serve.load_forecasts(self.conn, self.run_id)
        self.assertEqual(len(rows), len(self.forecasts))

    def test_missing_quantile_refused_and_not_written(self):
        bad = _band_forecast(self.commodity_id, self.state_id, 501, 9003,
                             None, 120.0, 180.0)
        with self.assertRaises(bands.IncompleteBand):
            serve.write_forecasts(self.conn, self.run_id, [bad])
        rows = serve.load_forecasts(self.conn, self.run_id)
        self.assertEqual(len(rows), len(self.forecasts))

    def test_engine_band_roundtrips_through_the_store(self):
        start = dt.date(2025, 1, 1)
        series = [(start + dt.timedelta(days=i),
                   100.0 + i * 0.05 + 4.0 * ((i % 7) / 7.0))
                  for i in range(200)]
        dates = [d for d, _ in series]
        prices = [p for _, p in series]
        tag = TAG + "-serve"
        run_id = persist.write_run(
            self.conn, run_tag=tag,
            config={"feature_version": "v2", "test": True})
        try:
            result = serve.serve_pair(
                dates, prices, 7, dates[-1],
                commodity_id=self.commodity_id, state_id=self.state_id,
                district_id=503, mandi_id=9005, name="served pair")
            self.assertTrue(result["served"])
            serve.write_forecasts(self.conn, run_id, [result])
            (row,) = serve.load_forecasts(self.conn, run_id)
            self.assertLessEqual(row["p10"], row["p50"])
            self.assertLessEqual(row["p50"], row["p90"])
            self.assertEqual(row["mandi_id"], 9005)
            self.assertEqual(row["horizon_days"], 7)
        finally:
            self.conn.execute(
                "DELETE FROM backtests.backtest_runs WHERE run_tag = %s",
                (tag,))


class ReconciliationReportTests(unittest.TestCase):
    """Story 3.2 REQ-24: parent vs children against the stated tolerance."""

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
        cls.tag = TAG + "-recon"
        cls.run_id = persist.write_run(
            cls.conn, run_tag=cls.tag,
            config={"feature_version": "v2", "test": True})
        cls.forecasts = [
            _band_forecast(cls.commodity_id, cls.state_id, 601, 0,
                           190.0, 222.0, 250.0, name="Ragi district 601"),
            _band_forecast(cls.commodity_id, cls.state_id, 601, 9101,
                           95.0, 110.0, 130.0, name="mandi 9101"),
            _band_forecast(cls.commodity_id, cls.state_id, 601, 9102,
                           98.0, 112.0, 128.0, name="mandi 9102"),
        ]
        report = bands.reconcile_parents(cls.forecasts)
        annotated = bands.annotate_reconciliation(cls.forecasts, report)
        serve.write_forecasts(cls.conn, cls.run_id, annotated)
        cls.skew_tag = TAG + "-recon-skew"
        cls.skew_run_id = persist.write_run(
            cls.conn, run_tag=cls.skew_tag,
            config={"feature_version": "v2", "test": True, "skew": True})
        skewed = [
            _band_forecast(cls.commodity_id, cls.state_id, 602, 0,
                           170.0, 200.0, 235.0, name="Ragi district 602"),
            _band_forecast(cls.commodity_id, cls.state_id, 602, 9103,
                           95.0, 110.0, 130.0, name="mandi 9103"),
            _band_forecast(cls.commodity_id, cls.state_id, 602, 9104,
                           98.0, 112.0, 128.0, name="mandi 9104"),
        ]
        skew_report = bands.reconcile_parents(skewed)
        serve.write_forecasts(
            cls.conn, cls.skew_run_id,
            bands.annotate_reconciliation(skewed, skew_report))

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute(
            """DELETE FROM backtests.backtest_runs
                WHERE run_tag = ANY(%s)""", ([cls.tag, cls.skew_tag],))
        cls._conn_ctx.__exit__(None, None, None)

    def test_reconciliation_query_matches_children_within_tolerance(self):
        rows = serve.load_forecasts(self.conn, self.run_id)
        report = bands.reconcile_parents(rows)
        self.assertEqual(len(report), 1)
        row = report[0]
        self.assertEqual(row["parent_level"], "district")
        self.assertIn("district=601", row["parent_name"])
        self.assertAlmostEqual(row["parent_value"], 222.0)
        self.assertAlmostEqual(row["children_value"], 222.0)
        self.assertAlmostEqual(row["difference"], 0.0)
        self.assertEqual(row["n_children"], 2)
        self.assertEqual(row["tolerance"], bands.RECON_TOLERANCE_PCT)
        self.assertTrue(row["reconciled"])
        self.assertEqual(bands.breaches(report), [])

    def test_breach_report_names_parent_both_values_difference(self):
        rows = serve.load_forecasts(self.conn, self.skew_run_id)
        report = bands.reconcile_parents(rows)
        self.assertEqual(len(report), 1)
        row = report[0]
        self.assertFalse(row["reconciled"])
        self.assertIn("district=602", row["parent_name"])
        self.assertAlmostEqual(row["parent_value"], 200.0)
        self.assertAlmostEqual(row["children_value"], 222.0)
        self.assertAlmostEqual(row["difference"], -22.0)
        self.assertEqual(len(bands.breaches(report)), 1)
        parent = [r for r in rows if r["mandi_id"] == 0][0]
        self.assertEqual(parent["reconciliation"]["parent_name"],
                         "Ragi district 602")
        self.assertFalse(parent["reconciled"])
        self.assertAlmostEqual(
            parent["reconciliation"]["difference"], -22.0)

    def test_breach_does_not_overwrite_children(self):
        rows = serve.load_forecasts(self.conn, self.skew_run_id)
        by_mandi = {row["mandi_id"]: row for row in rows}
        self.assertEqual(by_mandi[9103]["p50"], 110.0)
        self.assertEqual(by_mandi[9104]["p50"], 112.0)
        self.assertEqual(by_mandi[0]["p50"], 200.0)
        report = bands.reconcile_parents(rows)
        self.assertFalse(report[0]["reconciled"])

    def test_reconciliation_recorded_per_forecast(self):
        rows = serve.load_forecasts(self.conn, self.run_id)
        by_id = {(row["district_id"], row["mandi_id"]): row for row in rows}
        self.assertTrue(by_id[(601, 0)]["reconciled"])
        self.assertEqual(
            by_id[(601, 0)]["reconciliation"]["parent_name"],
            "Ragi district 601")
        self.assertFalse(by_id[(601, 9101)]["reconciled"])
        self.assertIsNone(by_id[(601, 9101)]["reconciliation"])


CHAMPION_ORIGIN = BAND_ORIGIN


def _champion_record(commodity_id, state_id, district_id, mandi_id, *,
                     champion="naive", baseline_served=True,
                     origin=CHAMPION_ORIGIN):
    return {
        "commodity_id": commodity_id, "state_id": state_id,
        "district_id": district_id, "mandi_id": mandi_id,
        "horizon_days": 7, "origin_date": origin,
        "champion": champion, "mape": 12.0, "naive_mape": 12.0,
        "fold_count": 3,
        "fold_set": ["2025-10-31", "2025-11-30", "2025-12-31"],
        "n_obs": 3, "fold_errors": [-2.0, 1.0, 3.0],
        "baseline_served": baseline_served,
        "reason": ("no candidate beat the baseline: best non-baseline "
                   "direct_lgbm median MAPE 15.0000% vs naive 12.0000%; "
                   "serving naive"),
        "per_model": {"direct_lgbm": 15.0, "naive": 12.0,
                      "seasonal_naive": 20.0},
    }


class ChampionRegistryTests(unittest.TestCase):
    """Story 3.3: champion registry round-trip and coverage (OKR-6)."""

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
        cls.full_tag = TAG + "-champ-full"
        cls.part_tag = TAG + "-champ-part"
        cls.full_run = persist.write_run(
            cls.conn, run_tag=cls.full_tag,
            config={"feature_version": "v2", "test": True})
        cls.part_run = persist.write_run(
            cls.conn, run_tag=cls.part_tag,
            config={"feature_version": "v2", "test": True})
        cls.served = [
            _band_forecast(cls.commodity_id, cls.state_id, 701, 0,
                           190.0, 222.0, 250.0, name="district 701"),
            _band_forecast(cls.commodity_id, cls.state_id, 701, 9201,
                           95.0, 110.0, 130.0, name="mandi 9201"),
        ]
        serve.write_forecasts(cls.conn, cls.full_run, cls.served)
        serve.write_forecasts(cls.conn, cls.part_run, cls.served)
        cls.records = [
            _champion_record(cls.commodity_id, cls.state_id, 701, 0,
                             champion="naive", baseline_served=True),
            _champion_record(cls.commodity_id, cls.state_id, 701, 9201,
                             champion="direct_lgbm", baseline_served=False),
        ]
        selection.write_champions(cls.conn, cls.full_run, cls.records)
        selection.write_champions(cls.conn, cls.part_run, cls.records[:1])

    @classmethod
    def tearDownClass(cls):
        cls.conn.execute(
            """DELETE FROM backtests.backtest_runs
                WHERE run_tag = ANY(%s)""",
            ([cls.full_tag, cls.part_tag],))
        cls._conn_ctx.__exit__(None, None, None)

    def test_registry_roundtrip(self):
        rows = selection.load_champions(self.conn, self.full_run)
        self.assertEqual(len(rows), 2)
        by_mandi = {row["mandi_id"]: row for row in rows}
        parent = by_mandi[0]
        self.assertEqual(parent["champion"], "naive")
        self.assertTrue(parent["baseline_served"])
        self.assertEqual(parent["fold_count"], 3)
        self.assertEqual(parent["fold_set"],
                         ["2025-10-31", "2025-11-30", "2025-12-31"])
        self.assertEqual(parent["fold_errors"], [-2.0, 1.0, 3.0])
        self.assertIn("direct_lgbm", parent["reason"])
        child = by_mandi[9201]
        self.assertFalse(child["baseline_served"])
        self.assertEqual(child["per_model"]["direct_lgbm"], 15.0)

    def test_rewrite_is_upsert_not_duplicate(self):
        selection.write_champions(self.conn, self.full_run, self.records)
        rows = selection.load_champions(self.conn, self.full_run)
        self.assertEqual(len(rows), 2)

    def test_coverage_full_when_every_served_pair_championed(self):
        summary = selection.champion_coverage(self.conn, self.full_run)
        self.assertEqual(summary["served_pairs"], 2)
        self.assertEqual(summary["with_champion"], 2)
        self.assertEqual(summary["share"], 1.0)
        self.assertEqual(summary["coverage_pct"], 100.0)
        self.assertEqual(summary["missing"], [])

    def test_missing_champion_reported_not_hidden(self):
        summary = selection.champion_coverage(self.conn, self.part_run)
        self.assertEqual(summary["served_pairs"], 2)
        self.assertEqual(summary["with_champion"], 1)
        self.assertEqual(summary["share"], 0.5)
        (missing,) = summary["missing"]
        self.assertEqual(missing["mandi_id"], 9201)
        self.assertEqual(missing["horizon_days"], 7)

    def test_run_delete_cascades_champions(self):
        cascade_tag = TAG + "-champ-cascade"
        run_id = persist.write_run(
            self.conn, run_tag=cascade_tag,
            config={"feature_version": "v2", "test": True})
        selection.write_champions(
            self.conn, run_id,
            [_champion_record(self.commodity_id, self.state_id, 702, 9202)])
        self.assertEqual(len(selection.load_champions(self.conn, run_id)), 1)
        self.conn.execute(
            "DELETE FROM backtests.backtest_runs WHERE run_tag = %s",
            (cascade_tag,))
        self.assertEqual(len(selection.load_champions(self.conn, run_id)), 0)


def daily_series():
    """Deterministic 200-day sawtooth series with known backtest output."""
    import datetime as dt
    start = dt.date(2025, 1, 1)
    return [(start + dt.timedelta(days=i), 100.0 + (i % 7) * 2.0)
            for i in range(200)]


if __name__ == "__main__":
    unittest.main()
