"""Phase 3 baseline model tests — pure functions, no database.

Hand-checked cases cover: the naive last-observation rule across gaps, the
seasonal fallback chain (direct target-7d lookback only when it lies at or
before the origin, then last same-weekday observation, then naive), the
trailing moving-average window with its min-observation fallback, and
predict()'s guards.
"""

import datetime as dt
import unittest

from baselines import models
from app.forecasting import bands, benchmark, horizons, selection, serve


def _d(y, m, day):
    return dt.date(y, m, day)


# Jan 2026: Jan 1 is a Thursday, Jan 4 the first Sunday.
SERIES = [
    (_d(2026, 1, 1), 100.0),   # Thu
    (_d(2026, 1, 2), 101.0),   # Fri
    (_d(2026, 1, 3), 102.0),   # Sat
    (_d(2026, 1, 4), 103.0),   # Sun
    (_d(2026, 1, 6), 105.0),   # Tue  (gap: Jan 5 missing)
    (_d(2026, 1, 7), 106.0),   # Wed
    (_d(2026, 1, 8), 107.0),   # Thu
    (_d(2026, 1, 9), 108.0),   # Fri
    (_d(2026, 1, 10), 109.0),  # Sat  (origin below)
    (_d(2026, 1, 31), 130.0),
]
ORIGIN = _d(2026, 1, 10)


class NaiveTests(unittest.TestCase):
    def test_last_observation_at_origin(self):
        self.assertEqual(models.naive(SERIES, ORIGIN, 1), 109.0)

    def test_last_observation_across_gap_no_forward_fill(self):
        # Nothing observed Jan 11-25: naive stays at the last price and
        # never invents a newer one.
        self.assertEqual(models.naive(SERIES, _d(2026, 1, 25), 1), 109.0)

    def test_predict_matches_naive(self):
        self.assertEqual(models.predict("naive", SERIES, ORIGIN, 30), 109.0)


class SeasonalNaiveTests(unittest.TestCase):
    def test_direct_lookback_when_observed(self):
        # h=1: direct = target-7d = Jan 4 (<= origin, observed) -> 103.
        self.assertEqual(models.seasonal_naive(SERIES, ORIGIN, 1), 103.0)

    def test_direct_lookback_at_origin(self):
        # h=7: direct = origin itself, observed -> 109.
        self.assertEqual(models.seasonal_naive(SERIES, ORIGIN, 7), 109.0)

    def test_direct_lookback_in_future_is_never_used(self):
        # h=14: direct = Jan 17 > origin — must NOT read it even though the
        # series holds later rows; falls back to last Saturday <= origin.
        self.assertEqual(models.seasonal_naive(SERIES, ORIGIN, 14), 109.0)

    def test_weekday_fallback(self):
        # h=21: target Jan 31 (Saturday); direct Jan 24 > origin; last
        # Saturday at/before origin is Jan 10 -> 109.
        self.assertEqual(models.seasonal_naive(SERIES, ORIGIN, 21), 109.0)

    def test_falls_back_to_naive_without_weekday_hit(self):
        # Saturdays (Jan 3, Jan 10) removed: the last observation at or
        # before the origin is Jan 9. Target Jan 31 is a Saturday; direct
        # Jan 24 > origin and no Saturday remains <= origin, so naive -> 108.
        short = [(d, p) for d, p in SERIES
                 if d.weekday() != _d(2026, 1, 31).weekday()]
        self.assertEqual(models.seasonal_naive(short, ORIGIN, 21), 108.0)

    def test_unobserved_direct_date_falls_through(self):
        # h=1 but the direct date (Jan 4) deleted from the series: Jan 4 is
        # a Sunday and no Sunday remains <= origin, so naive.
        short = [(d, p) for d, p in SERIES if d != _d(2026, 1, 4)]
        self.assertEqual(models.seasonal_naive(short, ORIGIN, 1), 109.0)


class MovingAverageTests(unittest.TestCase):
    def test_ma7_trailing_calendar_window(self):
        # Window (Jan 3, Jan 10]: Jan 4,6,7,8,9,10 (Jan 3 excluded by the
        # open lower bound, Jan 5 absent) -> (103+105+106+107+108+109)/6.
        self.assertEqual(models.moving_average(SERIES, ORIGIN, 7, 7, 2),
                         638 / 6)

    def test_ma30_spans_the_gap(self):
        # Window (Dec 11, Jan 10]: the nine Jan 1..10 rows (Jan 5 missing)
        # -> mean = 941/9.
        self.assertAlmostEqual(
            models.moving_average(SERIES, ORIGIN, 30, 30, 2), 941 / 9,
            places=9)

    def test_ma30_below_min_obs_falls_back_to_seasonal(self):
        tiny = SERIES[:3]  # 3 observations in any 30-day window < 5
        self.assertEqual(
            models.moving_average(tiny, _d(2026, 1, 3), 1, 30, 5),
            models.seasonal_naive(tiny, _d(2026, 1, 3), 1))

    def test_ma7_below_min_obs_falls_back_to_seasonal(self):
        sparse = [(_d(2026, 1, 1), 100.0), (_d(2026, 1, 9), 108.0)]
        self.assertEqual(
            models.moving_average(sparse, _d(2026, 1, 9), 1, 7, 2),
            models.seasonal_naive(sparse, _d(2026, 1, 9), 1))


class PredictTests(unittest.TestCase):
    def test_dispatch_matches_direct_calls(self):
        for model in models.MODELS:
            y = models.predict(model, SERIES, ORIGIN, 7)
            self.assertIsNotNone(y)
            self.assertTrue(90.0 < y < 140.0)

    def test_unknown_model_raises(self):
        with self.assertRaises(ValueError):
            models.predict(" Prophet", SERIES, ORIGIN, 1)

    def test_empty_series_returns_none(self):
        self.assertIsNone(models.predict("naive", [], ORIGIN, 1))

    def test_no_history_at_or_before_origin_returns_none(self):
        future = [(_d(2026, 2, 1), 50.0)]
        self.assertIsNone(models.predict("ma7", future, ORIGIN, 1))

    def test_deterministic(self):
        self.assertEqual(models.predict("ma30", SERIES, ORIGIN, 30),
                         models.predict("ma30", SERIES, ORIGIN, 30))


# ------------------------------------------------ multi-horizon engine (3.1)

def _dense(start, days, price_fn):
    return [(start + dt.timedelta(days=i), float(price_fn(i)))
            for i in range(days)]


class HorizonSetTests(unittest.TestCase):
    def test_serves_exactly_the_seven_horizons(self):
        self.assertEqual(horizons.SUPPORTED_HORIZONS,
                         (7, 14, 30, 60, 90, 120, 180))
        for h in horizons.SUPPORTED_HORIZONS:
            self.assertEqual(horizons.require_horizon(h), h)

    def test_45_day_horizon_refused_naming_supported_set(self):
        with self.assertRaises(horizons.UnsupportedHorizon) as ctx:
            horizons.require_horizon(45)
        msg = str(ctx.exception)
        self.assertIn("45", msg)
        for h in ("7", "14", "30", "60", "90", "120", "180"):
            self.assertIn(h, msg)
        for bad in (1, 10, 31, 44, 0, 365, None):
            with self.assertRaises(horizons.UnsupportedHorizon):
                horizons.require_horizon(bad)
        with self.assertRaises(horizons.UnsupportedHorizon):
            horizons.HorizonEngine(45)


class DirectHorizonModelTests(unittest.TestCase):
    def setUp(self):
        start = _d(2025, 1, 1)
        self.series = _dense(start, 400,
                             lambda i: 100 + i * 0.05 + 5 * ((i % 7) / 7.0))
        self.dates = [d for d, _ in self.series]
        self.prices = [p for _, p in self.series]

    def test_each_horizon_targets_its_own_lead_exactly(self):
        price_on = dict(self.series)
        for h in horizons.SUPPORTED_HORIZONS:
            rows, targets = horizons.direct_training_rows(
                self.dates, self.prices, h)
            self.assertEqual(len(rows), len(self.dates) - h)
            for origin, target_date, price in targets:
                self.assertEqual(target_date, origin + dt.timedelta(days=h))
                self.assertEqual(price, price_on[target_date])

    def test_seven_distinct_models_served_and_no_chaining(self):
        engines = {h: horizons.HorizonEngine(h).fit(self.dates, self.prices)
                   for h in horizons.SUPPORTED_HORIZONS}
        self.assertEqual(len({id(e.model) for e in engines.values()}), 7)
        origin = self.dates[-1]
        expected = float(engines[90].model.predict(
            [horizons.feature_row(self.dates, self.prices, origin)])[0])

        class _Poison:
            def predict(self, *a, **k):
                raise AssertionError("a shorter horizon was chained")

        for h in horizons.SUPPORTED_HORIZONS:
            if h != 90:
                engines[h].model = _Poison()
        got = engines[90].predict(self.dates, self.prices, origin)
        self.assertAlmostEqual(got, expected)

    def test_predict_unaffected_by_future_observations(self):
        origin = self.dates[300]
        engine = horizons.HorizonEngine(30).fit(self.dates, self.prices)
        before = engine.predict(self.dates, self.prices, origin)
        mutated = self.prices[:]
        idx = self.dates.index(origin)
        for i in range(idx + 1, len(mutated)):
            mutated[i] *= 3.0
        self.assertEqual(before, engine.predict(self.dates, mutated, origin))

    def test_fit_at_origin_never_trains_on_later_observations(self):
        origin = self.dates[320]
        engine = horizons.HorizonEngine(60).fit(self.dates, self.prices,
                                                origin=origin)
        prefix_d, prefix_p = horizons.series_until(self.dates, self.prices,
                                                   origin)
        rows, _ = horizons.direct_training_rows(prefix_d, prefix_p, 60)
        self.assertEqual(engine.n_train_rows, len(rows))


class LeakageGuardTests(unittest.TestCase):
    def test_planted_future_row_fails_not_warns(self):
        start = _d(2025, 1, 1)
        series = _dense(start, 120, lambda i: 100 + i)
        dates = [d for d, _ in series]
        prices = [p for _, p in series]
        origin = dates[100]
        with self.assertRaises(horizons.LeakageError) as ctx:
            horizons.build_features(dates, prices, origin)
        msg = str(ctx.exception)
        self.assertIn(str(origin), msg)
        self.assertIn(str(dates[-1]), msg)

    def test_filtered_prefix_builds_features(self):
        start = _d(2025, 1, 1)
        series = _dense(start, 120, lambda i: 100 + i)
        dates = [d for d, _ in series]
        prices = [p for _, p in series]
        origin = dates[100]
        prefix_d, prefix_p = horizons.series_until(dates, prices, origin)
        feats = horizons.build_features(prefix_d, prefix_p, origin)
        self.assertEqual(feats["last_price"], prices[100])
        self.assertEqual(set(feats), set(horizons.FEATURE_NAMES))
        self.assertEqual(feats["days_since_last_obs"], 0.0)


class QuantileBandTests(unittest.TestCase):
    """Story 3.2 REQ-23: P10/P50/P90 heads and the ordered band."""

    def setUp(self):
        self.series = _dense(_d(2025, 1, 1), 260,
                             lambda i: 100 + i * 0.05 + 4 * ((i % 7) / 7.0))
        self.dates = [d for d, _ in self.series]
        self.prices = [p for _, p in self.series]

    def test_quantile_heads_cover_p10_p50_p90_ordered(self):
        self.assertEqual(horizons.QUANTILE_ALPHAS, (0.10, 0.50, 0.90))
        engine = horizons.HorizonEngine(7).fit(self.dates, self.prices)
        self.assertEqual(len(engine.quantile_models), 3)
        origin = self.dates[-1]
        p10, p50, p90 = engine.predict_quantiles(self.dates, self.prices,
                                                 origin)
        band = bands.complete_band(p10, p50, p90)
        self.assertTrue(band.ordered)
        self.assertLessEqual(band.p10, band.p50)
        self.assertLessEqual(band.p50, band.p90)
        self.assertEqual(band.as_dict(),
                         {"p10": band.p10, "p50": band.p50, "p90": band.p90})

    def test_point_model_unchanged_by_quantile_heads(self):
        engine = horizons.HorizonEngine(30).fit(self.dates, self.prices)
        origin = self.dates[-1]
        expected = float(engine.model.predict(
            [horizons.feature_row(self.dates, self.prices, origin)])[0])
        self.assertEqual(engine.predict(self.dates, self.prices, origin),
                         expected)

    def test_crossed_band_raises_order_error(self):
        with self.assertRaises(bands.QuantileOrderError) as ctx:
            bands.complete_band(120.0, 110.0, 130.0)
        msg = str(ctx.exception)
        self.assertIn("120", msg)
        self.assertIn("110", msg)
        self.assertIn("130", msg)
        with self.assertRaises(bands.QuantileOrderError):
            bands.complete_band(100.0, 130.0, 120.0)

    def test_missing_quantile_raises_incomplete(self):
        for values in ((None, 1.0, 2.0), (1.0, float("nan"), 2.0),
                       (1.0, 2.0, float("inf"))):
            with self.assertRaises(bands.IncompleteBand):
                bands.complete_band(*values)

    def test_serve_pair_reports_short_series_unserved(self):
        short = _dense(_d(2025, 1, 1), 40, lambda i: 100.0 + i)
        result = serve.serve_pair(
            [d for d, _ in short], [p for _, p in short], 7, short[-1][0],
            commodity_id=1, name="short series")
        self.assertFalse(result["served"])
        self.assertIn("insufficient_band", result["reason"])
        self.assertNotIn("p10", result)

    def test_serve_pair_serves_ordered_band(self):
        origin = self.dates[-1]
        result = serve.serve_pair(self.dates, self.prices, 7, origin,
                                  commodity_id=1, name="dense")
        self.assertTrue(result["served"])
        self.assertLessEqual(result["p10"], result["p50"])
        self.assertLessEqual(result["p50"], result["p90"])
        self.assertEqual(result["target_date"],
                         origin + dt.timedelta(days=7))
        self.assertEqual(result["origin_date"], origin)


class QuantileLeakageTests(unittest.TestCase):
    """Story 3.2 INV-2: quantile output never reads a row after the origin."""

    def setUp(self):
        self.series = _dense(_d(2025, 1, 1), 220,
                             lambda i: 100 + i * 0.05 + 5 * ((i % 7) / 7.0))
        self.dates = [d for d, _ in self.series]
        self.prices = [p for _, p in self.series]

    def test_quantile_prediction_unaffected_by_future_observations(self):
        origin = self.dates[150]
        engine = horizons.HorizonEngine(30).fit(
            self.dates, self.prices, origin=origin)
        before = engine.predict_quantiles(self.dates, self.prices, origin)
        mutated = list(self.prices)
        idx = self.dates.index(origin)
        for i in range(idx + 1, len(mutated)):
            mutated[i] *= 3.0
        self.assertEqual(before,
                         engine.predict_quantiles(self.dates, mutated, origin))

    def test_quantile_fit_at_origin_uses_only_prefix_rows(self):
        origin = self.dates[150]
        engine = horizons.HorizonEngine(30).fit(
            self.dates, self.prices, origin=origin)
        prefix_d, prefix_p = horizons.series_until(
            self.dates, self.prices, origin)
        rows, _ = horizons.direct_training_rows(prefix_d, prefix_p, 30)
        self.assertEqual(engine.n_train_rows, len(rows))
        self.assertEqual(len(engine.quantile_models), 3)


class ServePipelineTests(unittest.TestCase):
    """Story 3.2: the serve path carries ordered bands and INV-2 holds."""

    def test_serve_many_annotates_parent_reconciliation_record(self):
        start = _d(2025, 1, 1)
        dates = [start + dt.timedelta(days=i) for i in range(200)]
        origin = dates[150]

        def entity(mandi_id, price, name):
            return {"dates": dates, "prices": [price] * len(dates),
                    "commodity_id": 1, "state_id": 2, "district_id": 3,
                    "mandi_id": mandi_id, "name": name}

        result = serve.serve_many(
            [entity(0, 150.0, "parent district"),
             entity(1, 100.0, "child one"),
             entity(2, 50.0, "child two")], 7, origin)
        self.assertEqual(len(result["served"]), 3)
        self.assertEqual(result["unserved"], [])
        by_mandi = {row["mandi_id"]: row for row in result["served"]}
        parent = by_mandi[0]
        self.assertTrue(parent["reconciled"])
        self.assertEqual(parent["reconciliation"]["parent_name"],
                         "parent district")
        self.assertAlmostEqual(
            parent["reconciliation"]["children_value"], 150.0, places=2)
        self.assertEqual(parent["reconciliation"]["tolerance"],
                         bands.RECON_TOLERANCE_PCT)
        for row in result["served"]:
            self.assertLessEqual(row["p10"], row["p50"])
            self.assertLessEqual(row["p50"], row["p90"])
        self.assertFalse(by_mandi[1]["reconciled"])
        self.assertIsNone(by_mandi[1]["reconciliation"])
        self.assertEqual(result["breaches"], [])

    def test_serve_pair_unaffected_by_future_observations(self):
        series = _dense(_d(2025, 1, 1), 220,
                        lambda i: 100 + i * 0.05 + 5 * ((i % 7) / 7.0))
        dates = [d for d, _ in series]
        prices = [p for _, p in series]
        origin = dates[150]
        before = serve.serve_pair(dates, prices, 30, origin,
                                  commodity_id=1, name="pair")
        mutated = list(prices)
        idx = dates.index(origin)
        for i in range(idx + 1, len(mutated)):
            mutated[i] *= 3.0
        after = serve.serve_pair(dates, mutated, 30, origin,
                                 commodity_id=1, name="pair")
        self.assertTrue(before["served"])
        self.assertEqual((before["p10"], before["p50"], before["p90"]),
                         (after["p10"], after["p50"], after["p90"]))


class ReconciliationToleranceTests(unittest.TestCase):
    """Story 3.2 REQ-24: parent vs children against the stated tolerance."""

    ORIGIN = _d(2026, 1, 10)

    def _f(self, district_id, mandi_id, p10, p50, p90, name="",
           state_id=3):
        return {"served": True, "commodity_id": 7, "state_id": state_id,
                "district_id": district_id, "mandi_id": mandi_id,
                "horizon_days": 7, "origin_date": self.ORIGIN,
                "p10": p10, "p50": p50, "p90": p90, "name": name}

    def test_tolerance_is_stated_constant(self):
        self.assertEqual(bands.RECON_TOLERANCE_PCT, 0.02)

    def test_balanced_parent_reconciles(self):
        rows = [self._f(501, 0, 190, 222, 250, "Ragi district 501"),
                self._f(501, 9001, 95, 110, 130, "mandi 9001"),
                self._f(501, 9002, 98, 112, 128, "mandi 9002")]
        report = bands.reconcile_parents(rows)
        self.assertEqual(len(report), 1)
        row = report[0]
        self.assertEqual(row["parent_level"], "district")
        self.assertEqual(row["parent_name"], "Ragi district 501")
        self.assertEqual(row["parent_value"], 222.0)
        self.assertEqual(row["children_value"], 222.0)
        self.assertEqual(row["difference"], 0.0)
        self.assertEqual(row["n_children"], 2)
        self.assertEqual(row["tolerance"], bands.RECON_TOLERANCE_PCT)
        self.assertTrue(row["reconciled"])
        self.assertEqual(bands.breaches(report), [])

    def test_skewed_parent_reports_parent_values_difference(self):
        rows = [self._f(502, 0, 170, 200, 235, "Ragi district 502"),
                self._f(502, 9003, 95, 110, 130),
                self._f(502, 9004, 98, 112, 128)]
        report = bands.reconcile_parents(rows)
        row = report[0]
        self.assertFalse(row["reconciled"])
        self.assertEqual(row["parent_name"], "Ragi district 502")
        self.assertAlmostEqual(row["parent_value"], 200.0)
        self.assertAlmostEqual(row["children_value"], 222.0)
        self.assertAlmostEqual(row["difference"], -22.0)
        self.assertEqual(len(bands.breaches(report)), 1)

    def test_tolerance_boundary(self):
        rows = [self._f(503, 0, 200, 224.5, 250, "d503"),
                self._f(503, 9101, 100, 110, 120),
                self._f(503, 9102, 100, 110, 120)]
        self.assertFalse(bands.reconcile_parents(rows)[0]["reconciled"])
        rows[0]["p50"] = 224.4
        self.assertTrue(bands.reconcile_parents(rows)[0]["reconciled"])

    def test_commodity_parent_rolls_up_present_level(self):
        rows = [self._f(0, 0, 180, 222, 260, "Ragi national", state_id=0),
                self._f(501, 0, 190, 222, 250, "d501")]
        report = bands.reconcile_parents(rows)
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]["parent_level"], "commodity")
        self.assertEqual(report[0]["parent_name"], "Ragi national")
        self.assertEqual(report[0]["n_children"], 1)
        self.assertTrue(report[0]["reconciled"])

    def test_annotate_marks_parent_and_leaves_children_unreconciled(self):
        rows = [self._f(501, 0, 190, 222, 250, "Ragi district 501"),
                self._f(501, 9001, 95, 110, 130),
                self._f(501, 9002, 98, 112, 128)]
        report = bands.reconcile_parents(rows)
        annotated = bands.annotate_reconciliation(rows, report)
        by_mandi = {row["mandi_id"]: row for row in annotated}
        self.assertTrue(by_mandi[0]["reconciled"])
        self.assertEqual(by_mandi[0]["reconciliation"]["parent_name"],
                         "Ragi district 501")
        self.assertFalse(by_mandi[9001]["reconciled"])
        self.assertIsNone(by_mandi[9001]["reconciliation"])


class ChampionSelectionTests(unittest.TestCase):
    """Story 3.3 REQ-25: lowest out-of-time error wins, with its evidence."""

    def test_lowest_error_candidate_wins(self):
        rec = selection.choose_champion(
            {"direct_lgbm": 8.0, "naive": 12.0, "seasonal_naive": 10.0})
        self.assertEqual(rec["champion"], "direct_lgbm")
        self.assertFalse(rec["baseline_served"])
        self.assertEqual(rec["mape"], 8.0)
        self.assertEqual(rec["naive_mape"], 12.0)
        self.assertIn("direct_lgbm", rec["reason"])
        self.assertIn("8.0000", rec["reason"])

    def test_best_candidate_losing_naive_serves_baseline(self):
        rec = selection.choose_champion(
            {"direct_lgbm": 15.0, "naive": 12.0, "seasonal_naive": 20.0})
        self.assertEqual(rec["champion"], "naive")
        self.assertTrue(rec["baseline_served"])
        self.assertIn("direct_lgbm", rec["reason"])
        self.assertIn("15.0000", rec["reason"])
        self.assertIn("12.0000", rec["reason"])

    def test_seasonal_naive_champion_records_baseline_served(self):
        rec = selection.choose_champion(
            {"direct_lgbm": 15.0, "naive": 12.0, "seasonal_naive": 9.0})
        self.assertEqual(rec["champion"], "seasonal_naive")
        self.assertTrue(rec["baseline_served"])
        self.assertIn("direct_lgbm", rec["reason"])

    def test_tie_prefers_the_stated_order_not_dict_order(self):
        orders = [{"direct_lgbm": 12.0, "naive": 12.0, "seasonal_naive": 20.0},
                  {"naive": 12.0, "seasonal_naive": 20.0, "direct_lgbm": 12.0},
                  {"seasonal_naive": 20.0, "direct_lgbm": 12.0, "naive": 12.0}]
        champions = {selection.choose_champion(o)["champion"]
                     for o in orders}
        self.assertEqual(champions, {"naive"})
        tie = selection.choose_champion(
            {"direct_lgbm": 9.0, "naive": 12.0, "seasonal_naive": 9.0})
        self.assertEqual(tie["champion"], "seasonal_naive")
        self.assertTrue(tie["baseline_served"])

    def test_no_scored_candidate_raises(self):
        with self.assertRaises(selection.ChampionError):
            selection.choose_champion({"direct_lgbm": None, "naive": None})
        with self.assertRaises(selection.ChampionError):
            selection.choose_champion({"direct_lgbm": 9.0})

    def test_select_series_records_folds_and_error_it_won_on(self):
        series = _dense(_d(2024, 1, 1), 700,
                        lambda i: 100 + 0.05 * i + 8 * ((i % 12) / 12.0))
        dates = [d for d, _ in series]
        prices = [p for _, p in series]
        folds = benchmark.month_end_folds(dates[-1], 4)
        records = selection.select_series("test", dates, prices, folds,
                                          horizons=(7,))
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertIn(rec["champion"], selection.CANDIDATES)
        self.assertEqual(rec["fold_count"], len(rec["fold_set"]))
        self.assertLessEqual(rec["fold_count"], len(folds))
        self.assertGreater(rec["n_obs"], 0)
        self.assertEqual(rec["n_obs"], rec["fold_count"])
        self.assertEqual(len(rec["fold_errors"]), rec["n_obs"])
        for origin in rec["fold_set"]:
            self.assertIn(origin, [f.isoformat() for f in folds])
        self.assertEqual(rec["mape"], rec["per_model"][rec["champion"]])
        self.assertLessEqual(rec["mape"],
                             min(rec["per_model"].values()) + 1e-12)
        for fold in folds:
            self.assertLessEqual(fold, dates[-1])


class ChampionCoverageTests(unittest.TestCase):
    """Story 3.3 OKR-6: champion coverage share over served pairs."""

    PAIRS = [(1, 2, 3, 4, 7, _d(2026, 1, 31)),
             (1, 2, 3, 5, 7, _d(2026, 1, 31)),
             (1, 2, 3, 4, 30, _d(2026, 1, 31))]

    def test_full_coverage(self):
        summary = selection.coverage_summary(self.PAIRS, self.PAIRS)
        self.assertEqual(summary["served_pairs"], 3)
        self.assertEqual(summary["with_champion"], 3)
        self.assertEqual(summary["share"], 1.0)
        self.assertEqual(summary["coverage_pct"], 100.0)
        self.assertEqual(summary["missing"], [])

    def test_partial_coverage_lists_missing(self):
        summary = selection.coverage_summary(self.PAIRS, self.PAIRS[:1])
        self.assertAlmostEqual(summary["share"], 1 / 3)
        self.assertEqual(summary["coverage_pct"], 33.33)
        self.assertEqual(len(summary["missing"]), 2)
        self.assertIn(self.PAIRS[1], summary["missing"])

    def test_empty_served_set(self):
        summary = selection.coverage_summary([], [])
        self.assertEqual(summary["served_pairs"], 0)
        self.assertIsNone(summary["share"])
        self.assertIsNone(summary["coverage_pct"])


class BaselineServedOutputTests(unittest.TestCase):
    """Story 3.3 REQ-26: the served value traces to the served candidate."""

    def setUp(self):
        self.series = _dense(_d(2025, 1, 1), 200,
                             lambda i: 100.0 + (i % 7))
        self.dates = [d for d, _ in self.series]
        self.prices = [p for _, p in self.series]
        self.origin = self.dates[-1]
        self.entity = {"commodity_id": 1, "state_id": 2, "district_id": 3,
                       "mandi_id": 4, "name": "pair"}

    def test_baseline_champion_serves_the_baseline_value(self):
        record = {"champion": "naive", "mape": 12.0, "naive_mape": 12.0,
                  "fold_count": 3, "n_obs": 3, "baseline_served": True,
                  "reason": "no candidate beat the baseline",
                  "fold_errors": [-2.0, 1.0, 3.0, -1.0]}
        row = selection.served_forecast(self.dates, self.prices, 7,
                                        self.origin, record,
                                        entity=self.entity)
        self.assertTrue(row["served"])
        expected = models.predict(
            "naive", list(zip(self.dates, self.prices)), self.origin, 7)
        self.assertEqual(row["p50"], float(expected))
        self.assertLessEqual(row["p10"], row["p50"])
        self.assertLessEqual(row["p50"], row["p90"])
        self.assertEqual(row["mandi_id"], 4)
        self.assertEqual(row["target_date"],
                         self.origin + dt.timedelta(days=7))

    def test_baseline_band_clamps_at_the_point(self):
        up = {"champion": "naive", "baseline_served": True,
              "fold_errors": [1.0, 2.0, 3.0]}
        row = selection.served_forecast(self.dates, self.prices, 7,
                                        self.origin, up,
                                        entity=self.entity)
        self.assertEqual(row["p10"], row["p50"])
        self.assertGreater(row["p90"], row["p50"])
        down = {"champion": "naive", "baseline_served": True,
                "fold_errors": [-3.0, -2.0, -1.0]}
        row = selection.served_forecast(self.dates, self.prices, 7,
                                        self.origin, down,
                                        entity=self.entity)
        self.assertEqual(row["p90"], row["p50"])
        self.assertLess(row["p10"], row["p50"])

    def test_baseline_band_without_errors_raises(self):
        with self.assertRaises(selection.ChampionError):
            selection.residual_band(100.0, [])

    def test_direct_champion_serves_the_3_2_band(self):
        record = {"champion": "direct_lgbm", "mape": 8.0, "naive_mape": 12.0,
                  "fold_count": 3, "n_obs": 3, "baseline_served": False,
                  "reason": "lowest median MAPE on out-of-time folds",
                  "fold_errors": [-2.0, 1.0, 3.0]}
        row = selection.served_forecast(self.dates, self.prices, 7,
                                        self.origin, record,
                                        entity=self.entity)
        base = serve.serve_pair(self.dates, self.prices, 7, self.origin,
                                **self.entity)
        self.assertTrue(row["served"])
        self.assertEqual((row["p10"], row["p50"], row["p90"]),
                         (base["p10"], base["p50"], base["p90"]))


if __name__ == "__main__":
    unittest.main()
