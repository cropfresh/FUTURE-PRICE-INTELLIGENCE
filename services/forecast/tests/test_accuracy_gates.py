"""Accuracy-gate acceptance tests for the forecasting ladder.

These run against the REAL walk-forward backtest evidence in
`model_selection` (produced by scripts/backtest.py). Each tier is a
stronger acceptance bar for the pairs the engine serves forecasts for:

  Tier 1 (acceptable):  pairs passing the 12% gate must average < 10% MAPE
  Tier 2 (strong):      the same served set must average <= 7.5% MAPE
  Tier 3 (advanced):    the tightest subset (<= 10% gate) must average <= 5% MAPE

Run:  DATABASE_URL=... python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import DATABASE_URL  # noqa: E402
from app.db import connect  # noqa: E402
from app.forecasting.engine import GATE_MAPE  # noqa: E402

TIER2_MAX = 0.075   # strong acceptance bar
TIER3_MAX = 0.05    # most advanced acceptance bar
MIN_SERVED_PAIRS = 100  # guardrail: gate must leave a usable number of pairs


def _served_stats(gate: float) -> tuple[int, float]:
    """(count, avg MAPE) of pairs whose HELD-OUT backtest MAPE is at or under
    `gate`. FPI-003: the gate reads holdout_mape (final fold, never used for
    selection), not the selection-fold `mape`, which is optimistic."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*), AVG(holdout_mape) FROM model_selection "
            "WHERE holdout_mape IS NOT NULL AND holdout_mape <= %s",
            (gate,),
        )
        count, avg = cur.fetchone()
    return int(count), float(avg or 0)


class AccuracyGateTiers(unittest.TestCase):
    """Acceptance tiers: each test is a stronger bar than the last."""

    def test_tier1_served_avg_below_10_percent(self):
        """Acceptable: gated (served) pairs average < 10% MAPE."""
        n, avg = _served_stats(GATE_MAPE)
        self.assertGreater(n, MIN_SERVED_PAIRS, f"only {n} served pairs")
        self.assertLess(avg, 0.10, f"served avg MAPE {avg:.4f} >= 10%")

    def test_tier2_served_avg_below_7_5_percent(self):
        """Strong: gated (served) pairs average <= 7.5% MAPE."""
        n, avg = _served_stats(GATE_MAPE)
        self.assertGreater(n, MIN_SERVED_PAIRS, f"only {n} served pairs")
        self.assertLessEqual(avg, TIER2_MAX, f"served avg MAPE {avg:.4f} > 7.5%")

    def test_tier3_tight_gate_avg_at_or_below_5_percent(self):
        """Most advanced: pairs under a 10% gate average <= 5% MAPE."""
        n, avg = _served_stats(0.10)
        self.assertGreater(n, MIN_SERVED_PAIRS, f"only {n} pairs in tight gate")
        self.assertLessEqual(avg, TIER3_MAX, f"tight-gate avg MAPE {avg:.4f} > 5%")


class GateConfig(unittest.TestCase):
    """The engine must actually enforce the gate the tiers assume."""

    def test_gate_is_12_percent(self):
        self.assertEqual(GATE_MAPE, 0.12)

    def test_gate_leaves_enough_coverage(self):
        """The 12% gate must keep at least half of the tested pairs."""
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*), COUNT(*) FILTER (WHERE mape <= %s) FROM model_selection", (GATE_MAPE,))
            total, served = cur.fetchone()
        self.assertGreater(total, 0, "model_selection is empty - run scripts/backtest.py first")
        self.assertGreaterEqual(served / total, 0.5, f"gate serves only {served}/{total}")


class BacktestHeldOutFold(unittest.TestCase):
    """FPI-003 regressions: held-out fold + seasonal-naive baseline (offline)."""

    def test_backtest_series_returns_holdout_and_naive(self):
        import datetime as dt

        import numpy as np

        from scripts.backtest import backtest_series
        dates = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(60)]
        prices = np.full(60, 100.0)
        out = backtest_series(dates, prices, folds=4)
        self.assertIsNotNone(out)
        best, sel_mape, summary, folds_used, n, holdout, naive = out
        self.assertEqual(folds_used, 4)
        self.assertIsNotNone(holdout, "no held-out score computed")
        self.assertIsNotNone(naive, "no seasonal-naive baseline computed")
        self.assertLessEqual(sel_mape, 0.001)
        self.assertLessEqual(holdout, 0.001)
        self.assertLessEqual(naive, 0.001)

    def test_backtest_series_result_has_seven_fields(self):
        import datetime as dt

        import numpy as np

        from scripts.backtest import backtest_series
        dates = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(60)]
        prices = np.linspace(200.0, 150.0, 60)
        out = backtest_series(dates, prices, folds=2)
        self.assertIsNotNone(out)
        self.assertEqual(len(out), 7,
                         "backtest_series must return (best, sel_mape, summary, "
                         "folds_used, n_obs, holdout_mape, naive_mape)")


class ForecastCanFall(unittest.TestCase):
    """FPI-003 regression: forecasts are no longer forced non-decreasing."""

    def test_forecast_series_predicts_a_drop(self):
        import datetime as dt

        import numpy as np

        from app.forecasting.engine import forecast_series
        dates = [dt.date(2026, 1, 1) + dt.timedelta(days=i) for i in range(42)]
        prices = list(np.linspace(200.0, 100.0, 42))
        out = forecast_series(list(zip(dates, prices)), horizon=7,
                              model="holt_winters")
        self.assertEqual(len(out), 7)
        ps = [o["forecast_price"] for o in out]
        self.assertLess(ps[-1], ps[0],
                        f"forecast cannot fall (old clamp behaviour): {ps}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
