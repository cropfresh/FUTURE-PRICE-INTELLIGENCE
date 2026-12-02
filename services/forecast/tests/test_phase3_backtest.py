"""Phase 3 backtest-engine tests — pure, no database.

Covers origin generation, exact-date actuals (no forward-filling), paired
fairness across models, hand-computed metrics, the approval rule, and the
causality/leakage guarantee: predictions and fold scales for origins at or
before a cut date are unchanged when every observation after that date is
mutated or deleted.
"""

import datetime as dt
import statistics
import unittest
from dataclasses import asdict

from baselines import backtest, models


def _d(y, m, day):
    return dt.date(y, m, day)


def daily(start, days, price_fn):
    return [(_d(2025, 1, 1) + dt.timedelta(days=i), float(price_fn(i)))
            for i in range(days)]


class EligibleOriginsTests(unittest.TestCase):
    def test_spacing_and_first_eligible(self):
        series = daily(2025, 181, lambda i: 100 + i)
        origins = backtest.eligible_origins(series)
        self.assertTrue(origins)
        for a, b in zip(origins, origins[1:]):
            self.assertEqual((b - a).days, backtest.ORIGIN_SPACING_DAYS)
        # Anchored at the first observation, every 30th day.
        self.assertEqual((origins[0] - series[0][0]).days
                         % backtest.ORIGIN_SPACING_DAYS, 0)
        # First origin needs MIN_OBS_TOTAL observations behind it.
        first_idx = (origins[0] - series[0][0]).days
        self.assertGreaterEqual(first_idx + 1, backtest.MIN_OBS_TOTAL)
        self.assertLessEqual(len(origins), backtest.MAX_ORIGINS)

    def test_last_twelve_cap(self):
        series = daily(2025, 400, lambda i: 100 + i)
        origins = backtest.eligible_origins(series)
        self.assertEqual(len(origins), backtest.MAX_ORIGINS)
        last_lag = (series[-1][0] - series[0][0]).days \
            % backtest.ORIGIN_SPACING_DAYS
        self.assertEqual(
            origins[-1], series[-1][0] - dt.timedelta(days=last_lag))

    def test_too_short_series_has_no_origins(self):
        series = daily(2025, 20, lambda i: 100 + i)
        self.assertEqual(backtest.eligible_origins(series), [])

    def test_prior_90d_eligibility(self):
        # 40 observations clumped in the first 40 days, then a huge gap:
        # origins after the gap lack 10 observations in their prior 90 days.
        series = daily(2025, 40, lambda i: 100 + i) + \
            [(_d(2025, 7, 1) + dt.timedelta(days=i), 200.0 + i)
             for i in range(30)]
        for origin in backtest.eligible_origins(series):
            prior_cut = origin - dt.timedelta(days=90)
            n_prior = sum(1 for d, _p in series
                          if prior_cut < d <= origin)
            self.assertGreaterEqual(n_prior, backtest.MIN_OBS_PRIOR_90D)


class CollectTests(unittest.TestCase):
    def test_exact_date_actuals_only(self):
        # Daily series, then delete every 8th date after the first origin so
        # some targets are missing: no point may exist for a missing target.
        series = daily(2025, 200, lambda i: 100 + (i % 10))
        drop = {series[0][0] + dt.timedelta(days=31 + 8 * k)
                for k in range(6)}
        gapped = [(d, p) for d, p in series if d not in drop]
        points, _preds, _scales = backtest.collect(gapped)
        for origin, horizon, target, _actual in points:
            self.assertEqual(target, origin + dt.timedelta(days=horizon))
            self.assertIn(target, dict(gapped))

    def test_all_models_predict_every_shared_point(self):
        series = daily(2025, 200, lambda i: 100 + (i % 7))
        points, preds, _scales = backtest.collect(series)
        self.assertTrue(points)
        for key in preds:
            self.assertEqual(set(preds[key]), set(models.MODELS))

    def test_paired_fairness_same_point_count_per_model(self):
        series = daily(2025, 200, lambda i: 100 + (i % 7))
        points, preds, _scales = backtest.collect(series)
        stats = backtest.evaluate(points, preds, {})
        for horizon in backtest.HORIZONS:
            counts = {stats[(m, horizon)]["n_points"]
                      for m in models.MODELS if (m, horizon) in stats}
            self.assertLessEqual(len(counts), 1)


class MetricMathTests(unittest.TestCase):
    def test_hand_computed_metrics_on_rising_series(self):
        # Price rises 1/day: for every origin o and horizon h the naive
        # prediction is p(o) and the actual is p(o+h), so the error is +h.
        series = daily(2025, 200, lambda i: 100 + i)
        points, preds, scales = backtest.collect(series)
        stats = backtest.evaluate(points, preds, scales)
        for h in backtest.HORIZONS:
            s = stats[("naive", h)]
            self.assertEqual(s["mae"], h)
            self.assertEqual(s["rmse"], h)
            # |e| = h per point -> sum|e| = h * n; WAPE = sum|e| / sum(actual).
            h_actuals = [a for (o, hh, _t, a) in points if hh == h]
            self.assertAlmostEqual(
                s["wape"], h * len(h_actuals) / sum(h_actuals), places=9)
            self.assertAlmostEqual(s["mase"], h, places=9)  # fold scale = 1
            self.assertAlmostEqual(s["rel_mae_naive"], 1.0, places=9)
            self.assertFalse(s["beats_naive"])
            self.assertFalse(s["approved"])
            self.assertEqual(s["n_points"],
                             len([1 for (o, hh, _t, _a) in points if hh == h]))

    def test_fold_scale_is_one_step_naive(self):
        series = daily(2025, 100, lambda i: 100 + (i % 4))
        points, _preds, scales = backtest.collect(series)
        for origin, scale in scales.items():
            diffs = [abs(series[i][1] - series[i - 1][1])
                     for i in range(1, len(series)) if series[i][0] <= origin]
            self.assertAlmostEqual(scale, statistics.fmean(diffs), places=9)

    def test_approval_rule_requires_beating_both_baselines(self):
        # Hand-built shared points: ma7 beats naive (0.4x) but only TIES
        # seasonal_naive (rel 1.0) — the strict < 1 rule must reject it.
        o1, o2 = _d(2025, 1, 31), _d(2025, 3, 2)
        points = [(o1, 1, o1 + dt.timedelta(days=1), 10.0),
                  (o2, 1, o2 + dt.timedelta(days=1), 20.0)]
        preds = {(o1, 1): {"naive": 14.0, "seasonal_naive": 12.0, "ma7": 12.0,
                           "ma30": 12.0},
                 (o2, 1): {"naive": 26.0, "seasonal_naive": 22.0, "ma7": 22.0,
                           "ma30": 22.0}}
        stats = backtest.evaluate(points, preds, {o1: 2.0, o2: 2.0})
        self.assertEqual(stats[("ma7", 1)]["rel_mae_naive"], 0.4)
        self.assertEqual(stats[("ma7", 1)]["rel_mae_seasonal"], 1.0)
        self.assertFalse(stats[("ma7", 1)]["approved"])
        self.assertFalse(stats[("seasonal_naive", 1)]["approved"])

    def test_approval_on_strict_beating(self):
        o1 = _d(2025, 1, 31)
        points = [(o1, h, o1 + dt.timedelta(days=h), float(10 + 2 * h))
                  for h in backtest.HORIZONS]
        preds = {(o1, h): {"naive": 10.0 + 4 * h,
                           "seasonal_naive": 10.0 + 3.5 * h,
                           "ma7": 10.0 + h, "ma30": 10.0 + h}
                 for h in backtest.HORIZONS}
        stats = backtest.evaluate(points, preds, {o1: 1.0})
        self.assertTrue(stats[("ma7", 1)]["beats_naive"])
        self.assertTrue(stats[("ma7", 1)]["beats_seasonal_naive"])
        self.assertFalse(stats[("ma7", 1)]["approved"])  # n_points=1 < 30

    def test_zero_actual_sum_yields_null_wape(self):
        o1 = _d(2025, 1, 31)
        points = [(o1, 1, o1 + dt.timedelta(days=1), 0.0)]
        preds = {(o1, 1): {m: 5.0 for m in models.MODELS}}
        stats = backtest.evaluate(points, preds, {o1: 1.0})
        self.assertIsNone(stats[("naive", 1)]["wape"])


class CausalityTests(unittest.TestCase):
    def test_predictions_unchanged_when_future_mutated_or_deleted(self):
        series = daily(2025, 300, lambda i: 100 + (i % 9) * 2)
        cut = _d(2025, 8, 15)
        before_points, before_preds, before_scales = backtest.collect(series)
        # Mutate every post-cut price AND delete half of them.
        mutated = [(d, p * 3.0 + 11.0) if d > cut else (d, p)
                   for d, p in series]
        mutated = [(d, p) for d, p in mutated
                   if d <= cut or (d.toordinal() % 2)]
        after_points, after_preds, after_scales = backtest.collect(mutated)

        def keyed(points, preds, scales):
            # Origins with every target <= cut: their points, predictions and
            # scales must be untouched by post-cut mutation/deletion.
            return {(o, h): ({m: preds[(o, h)][m] for m in models.MODELS},
                             a, scales.get(o))
                    for (o, h, _t, a) in points
                    if o <= cut - dt.timedelta(days=backtest.HORIZONS[-1])}

        self.assertTrue(keyed(before_points, before_preds, before_scales))
        self.assertEqual(keyed(before_points, before_preds, before_scales),
                         keyed(after_points, after_preds, after_scales))

    def test_no_prediction_reads_beyond_origin(self):
        # Recorded predictions for every origin must equal direct
        # models.predict() calls on the pre-origin slice only.
        series = daily(2025, 250, lambda i: 100 + (i % 11))
        points, preds, _scales = backtest.collect(series)
        self.assertTrue(points)
        for (origin, horizon), per_model in preds.items():
            pre = [(d, p) for d, p in series if d <= origin]
            for m in models.MODELS:
                self.assertEqual(
                    per_model[m], models.predict(m, pre, origin, horizon))


class RunSeriesTests(unittest.TestCase):
    def test_roundtrip_and_stats_shape(self):
        series = daily(2025, 200, lambda i: 100 + (i % 5))
        predictions, stats = backtest.run_series(
            series, grain="state", commodity_id=7, state_id=3)
        self.assertTrue(predictions)
        self.assertTrue(stats)
        row = asdict(predictions[0])
        for key in ("model", "grain", "commodity_id", "state_id", "mandi_id",
                    "origin_date", "horizon_days", "target_date", "y_pred",
                    "y_actual"):
            self.assertIn(key, row)
        self.assertEqual(row["grain"], "state")
        self.assertEqual(row["mandi_id"], 0)
        self.assertEqual(row["district_id"], 0)
        for (_m, _h), s in stats.items():
            self.assertIn("approved", s)
            self.assertIn("wape", s)


if __name__ == "__main__":
    unittest.main()
