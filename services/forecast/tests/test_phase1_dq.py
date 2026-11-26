"""Phase 1 data-quality rule tests (pure logic, no DB needed)."""
import unittest
from datetime import date, timedelta

from app.phase1.dq import (
    duplicate_groups,
    compute_score,
    is_pair_stale,
    is_thin_history,
    trailing_outlier_days,
)


def daily(start, count, value, jitter=0.0):
    return [(date(start.year, start.month, start.day) + timedelta(days=i), value)
            for i in range(count)]


class OutlierTests(unittest.TestCase):
    def test_planted_spike_is_flagged(self):
        rows = daily(date(2025, 1, 1), 60, 100.0) + [(date(2025, 3, 2), 1000.0)]
        rows.sort()
        flagged = trailing_outlier_days(rows)
        self.assertEqual(flagged, {date(2025, 3, 2)})

    def test_flat_series_fallback_flags_jump(self):
        # MAD == 0 (all identical values): fallback median +/- 50%.
        rows = [(date(2025, 1, 1) + timedelta(days=i), 100.0) for i in range(40)]
        rows.append((date(2025, 2, 10), 1000.0))
        rows.append((date(2025, 2, 11), 110.0))
        flagged = trailing_outlier_days(rows)
        self.assertEqual(flagged, {date(2025, 2, 10)})

    def test_normal_variation_not_flagged(self):
        rows = [(date(2025, 1, 1) + timedelta(days=i), 100.0 + (i % 5) * 2)
                for i in range(120)]
        self.assertEqual(trailing_outlier_days(rows), set())

    def test_early_history_never_flagged(self):
        rows = [(date(2025, 1, 1), 5.0)] + daily(date(2025, 1, 2), 5, 100.0)
        self.assertEqual(trailing_outlier_days(rows), set())


class DuplicateTests(unittest.TestCase):
    def test_duplicate_groups_detected(self):
        rows = [("Tomato", "M1", "Local", "A", date(2025, 1, 1)),
                ("Tomato", "M1", "Local", "A", date(2025, 1, 1)),
                ("Tomato", "M1", "Local", "A", date(2025, 1, 1)),
                ("Tomato", "M1", "Hybrid", "A", date(2025, 1, 1)),
                ("Tomato", "M1", "Local", "A", date(2025, 1, 2))]
        dups = duplicate_groups(rows)
        key = ("Tomato", "M1", "Local", "A", date(2025, 1, 1))
        self.assertEqual(list(dups), [key])
        self.assertEqual(dups[key], 3)

    def test_unique_rows_have_no_groups(self):
        rows = [("Tomato", "M1", "Local", "A", date(2025, 1, 1)),
                ("Tomato", "M1", "Hybrid", "A", date(2025, 1, 1))]
        self.assertEqual(duplicate_groups(rows), {})


class ScoreTests(unittest.TestCase):
    def test_clean_recent_pair_scores_100(self):
        self.assertEqual(compute_score(), 100.0)

    def test_score_formula(self):
        score = compute_score(missing_day_pct=0.1, dup_pct=0.02,
                              nonpositive_pct=0.01, missing_comp_pct=0.0,
                              outlier_day_pct=0.05, is_stale=True,
                              thin_history=True)
        expected = 100 - 35 * 0.1 - 15 * 0.02 - 10 * 0.01 - 15 * 0.05 - 10 - 5
        self.assertEqual(score, round(max(0.0, min(100.0, expected)), 2))

    def test_score_clamped_at_zero(self):
        self.assertEqual(
            compute_score(missing_day_pct=1.0, dup_pct=1.0, nonpositive_pct=1.0,
                          missing_comp_pct=1.0, outlier_day_pct=1.0, is_stale=True,
                          thin_history=True), 0.0)

    def test_staleness_boundary(self):
        gmax = date(2026, 11, 26)
        self.assertFalse(is_pair_stale(date(2026, 10, 27), gmax))   # exactly 30d
        self.assertTrue(is_pair_stale(date(2026, 10, 26), gmax))    # 31d
        self.assertFalse(is_pair_stale(None, gmax))

    def test_thin_history(self):
        self.assertTrue(is_thin_history(89, 200))
        self.assertTrue(is_thin_history(500, 60))
        self.assertFalse(is_thin_history(90, 90))


if __name__ == "__main__":
    unittest.main()
