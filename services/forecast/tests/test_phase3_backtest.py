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
from app.forecasting import benchmark, horizons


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


# ------------------------------------ multi-horizon benchmark harness (3.1)

WINDOW_FIRST = _d(2024, 11, 1)
WINDOW_LAST = _d(2026, 12, 1)
AS_OF = _d(2026, 12, 16)


def _dense(start, days, price_fn):
    dates = [start + dt.timedelta(days=i) for i in range(days)]
    prices = [float(price_fn(i)) for i in range(days)]
    return dates, prices


def _months_without(exclude=()):
    exclude = set(exclude)
    return {m for m in benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)
            if m not in exclude}


class CalendarFoldTests(unittest.TestCase):
    def test_folds_are_calendar_month_ends(self):
        folds = benchmark.month_end_folds(_d(2026, 12, 16), 3)
        self.assertEqual(folds, [_d(2026, 9, 30), _d(2026, 10, 31),
                                 _d(2026, 11, 30)])
        for f in folds:
            self.assertEqual(benchmark.month_end(f), f)

    def test_month_end_last_date_is_an_origin(self):
        folds = benchmark.month_end_folds(_d(2026, 12, 31), 12)
        self.assertEqual(folds[-1], _d(2026, 12, 31))
        self.assertEqual(len(folds), 12)

    def test_origins_step_by_calendar_month_not_rows(self):
        folds = benchmark.month_end_folds(_d(2026, 12, 16), 6)
        self.assertEqual(len(folds), 6)
        for a, b in zip(folds, folds[1:]):
            self.assertEqual(benchmark.month_end(a), a)
            self.assertEqual(
                benchmark.add_months(benchmark.month_start(a), 1),
                benchmark.month_start(b))
            self.assertTrue(28 <= (b - a).days <= 31)

    def test_no_fold_crosses_its_origin_expanding(self):
        dates, prices = _dense(_d(2024, 1, 1), 1000, lambda i: 100 + i * 0.1)
        folds = benchmark.month_end_folds(dates[-1], 12)
        prefixes = []
        for origin in folds:
            d, _ = horizons.series_until(dates, prices, origin)
            self.assertLessEqual(max(d), origin)
            prefixes.append(d)
        self.assertTrue(set(prefixes[0]) < set(prefixes[-1]))
        origin = folds[-1]
        engine = horizons.HorizonEngine(14).fit(dates, prices, origin=origin)
        prefix_d, prefix_p = horizons.series_until(dates, prices, origin)
        rows, _ = horizons.direct_training_rows(prefix_d, prefix_p, 14)
        self.assertEqual(engine.n_train_rows, len(rows))


class ContinuitySelectionTests(unittest.TestCase):
    def test_24_of_26_qualifies(self):
        early = benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)[:2]
        ok, reason = benchmark.qualify_series(
            _months_without(early), [], WINDOW_FIRST, WINDOW_LAST, AS_OF)
        self.assertTrue(ok)
        self.assertIn("24/26", reason)

    def test_empty_recent_months_excluded_with_reason(self):
        recent = benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)[-8:]
        ok, reason = benchmark.qualify_series(
            _months_without(recent), [], WINDOW_FIRST, WINDOW_LAST, AS_OF)
        self.assertFalse(ok)
        self.assertIn("18/26", reason)
        for m in recent:
            self.assertIn(m.isoformat(), reason)

    def test_verified_upstream_gap_covers_missing_months(self):
        recent = benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)[-4:]
        gaps = [(m, benchmark.month_end(m)) for m in recent]
        ok, reason = benchmark.qualify_series(
            _months_without(recent), gaps, WINDOW_FIRST, WINDOW_LAST, AS_OF)
        self.assertTrue(ok)
        self.assertIn("verified upstream gaps", reason)

    def test_partial_gap_does_not_cover(self):
        recent = benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)[-4:]
        gaps = [(m, min(benchmark.month_end(m), AS_OF))
                for m in recent[:-1]]
        ok, reason = benchmark.qualify_series(
            _months_without(recent), gaps, WINDOW_FIRST, WINDOW_LAST, AS_OF)
        self.assertFalse(ok)
        self.assertIn(recent[-1].isoformat(), reason)

    def test_month_days_after_as_of_not_required(self):
        recent = benchmark.window_months(WINDOW_FIRST, WINDOW_LAST)[-4:]
        gaps = [(m, min(benchmark.month_end(m), AS_OF)) for m in recent]
        ok, _ = benchmark.qualify_series(
            _months_without(recent), gaps, WINDOW_FIRST, WINDOW_LAST, AS_OF)
        self.assertTrue(ok)


class ContinuityBarFailureTests(unittest.TestCase):
    def test_below_bar_names_the_horizon(self):
        evaluated = {h: ["A", "B"] for h in horizons.SUPPORTED_HORIZONS}
        evaluated[90] = ["A"]
        with self.assertRaises(benchmark.ContinuityBarError) as ctx:
            benchmark.enforce_bar(evaluated, ["A", "B"])
        msg = str(ctx.exception)
        self.assertIn("90-day", msg)
        self.assertIn("below the continuity bar", msg)
        self.assertIn("B", msg)
        self.assertEqual(ctx.exception.failures[0]["horizon"], 90)

    def test_empty_horizons_fail_naming_each(self):
        evaluated = {h: ["A"] for h in horizons.SUPPORTED_HORIZONS}
        for h in (120, 180):
            evaluated[h] = []
        with self.assertRaises(benchmark.ContinuityBarError) as ctx:
            benchmark.enforce_bar(evaluated, ["A"])
        msg = str(ctx.exception)
        self.assertIn("120-day", msg)
        self.assertIn("180-day", msg)

    def test_on_the_bar_passes(self):
        evaluated = {h: ["A", "B"] for h in horizons.SUPPORTED_HORIZONS}
        benchmark.enforce_bar(evaluated, ["A", "B"])

    def test_only_requested_horizons_checked(self):
        benchmark.enforce_bar({7: ["A"]}, ["A"])


class PairedFairnessTests(unittest.TestCase):
    def test_all_models_scored_on_identical_points(self):
        dates, prices = _dense(
            _d(2025, 1, 1), 700,
            lambda i: 100 + i * 0.05 + 8 * ((i % 30) / 30.0))
        folds = [dates[400], dates[430], dates[460]]
        rows = benchmark.score_series("S", dates, prices, folds)
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row["preds"]), set(benchmark.MODEL_NAMES))
        stats = benchmark.summarize(rows)
        self.assertEqual(set(stats), set(horizons.SUPPORTED_HORIZONS))
        for h, hs in stats.items():
            counts = {hs["models"][m]["n_points"]
                      for m in benchmark.MODEL_NAMES}
            self.assertEqual(len(counts), 1, (h, counts))
            self.assertGreater(next(iter(counts)), 0)

    def test_insufficient_history_drops_row_for_every_model(self):
        # origin prefix 121 obs: h=90 has 31 training rows (>=30), h=120 has
        # 1 (InsufficientHistory) — the row vanishes for baselines too.
        dates, prices = _dense(_d(2025, 1, 1), 400, lambda i: 100 + i * 0.05)
        rows = benchmark.score_series("S", dates, prices, [dates[120]])
        self.assertEqual({r["horizon"] for r in rows},
                         {7, 14, 30, 60, 90})
        for row in rows:
            self.assertEqual(set(row["preds"]), set(benchmark.MODEL_NAMES))

    def test_exact_date_actuals_no_forward_fill(self):
        dates, prices = _dense(_d(2025, 1, 1), 500, lambda i: 100 + i * 0.05)
        origin = dates[400]
        dropped = origin + dt.timedelta(days=7)
        keep = [(d, p) for d, p in zip(dates, prices) if d != dropped]
        d2, p2 = [d for d, _ in keep], [p for _, p in keep]
        rows = benchmark.score_series("S", d2, p2, [origin])
        points = {(r["origin"], r["horizon"]) for r in rows}
        self.assertNotIn((origin, 7), points)
        self.assertIn((origin, 14), points)


class DegenerateExclusionTests(unittest.TestCase):
    def test_below_min_scoring_price_excluded_and_counted(self):
        def row(actual):
            return {"series": "S", "horizon": 7,
                    "origin": _d(2026, 1, 31), "target": _d(2026, 2, 7),
                    "actual": actual,
                    "preds": {m: actual for m in benchmark.MODEL_NAMES}}
        stats = benchmark.summarize([row(100.0), row(100.5), row(0.5)])
        self.assertEqual(stats[7]["n_rows"], 3)
        self.assertEqual(stats[7]["n_degenerate"], 1)
        for m in benchmark.MODEL_NAMES:
            self.assertLess(stats[7]["models"][m]["mape_median_pct"], 1.0)
            self.assertEqual(stats[7]["models"][m]["n_points"], 2)


class BenchmarkReportTests(unittest.TestCase):
    def test_report_has_seven_horizons_and_both_baselines_on_same_folds(self):
        folds = [_d(2026, 6, 30), _d(2026, 7, 31), _d(2026, 8, 31)]
        rows = []
        for label, scale in (("A", 1.0), ("B", 1.2)):
            dates, prices = _dense(
                _d(2024, 10, 1), 890,
                lambda i, s=scale: s * (100 + i * 0.05
                                        + 6 * ((i % 30) / 30.0)))
            rows.extend(benchmark.score_series(label, dates, prices, folds))
        report = benchmark.build_report(rows, folds, ["A", "B"], [])
        self.assertEqual(set(report["metrics"]),
                         {str(h) for h in horizons.SUPPORTED_HORIZONS})
        for h in horizons.SUPPORTED_HORIZONS:
            models_stats = report["metrics"][str(h)]["models"]
            self.assertEqual(set(models_stats),
                             {benchmark.DIRECT, "naive", "seasonal_naive"})
            n_points = {s["n_points"] for s in models_stats.values()}
            self.assertEqual(len(n_points), 1)
            self.assertGreater(next(iter(n_points)), 0)
            for s in models_stats.values():
                self.assertIsNotNone(s["mape_median_pct"])
                self.assertIsNotNone(s["mape_mean_pct"])
        self.assertEqual(report["evaluated"]["180"], ["A", "B"])


class SessionSettingsTests(unittest.TestCase):
    """INV-9: benchmark memory/planner settings are SET LOCAL, so they revert
    when the benchmark transaction closes. Connects read-only to the live DB."""

    def test_set_local_reverts_after_benchmark_step(self):
        from app.db import connect
        conn = connect(canonical_only=True)
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW work_mem")
                before = cur.fetchone()[0]
            with benchmark.benchmark_session(conn, work_mem="256MB"):
                with conn.cursor() as cur:
                    cur.execute("SHOW work_mem")
                    inside = cur.fetchone()[0]
            with conn.cursor() as cur:
                cur.execute("SHOW work_mem")
                after = cur.fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(inside, "256MB")
        self.assertEqual(after, before)


if __name__ == "__main__":
    unittest.main()
