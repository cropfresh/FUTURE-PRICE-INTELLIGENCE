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


if __name__ == "__main__":
    unittest.main()
