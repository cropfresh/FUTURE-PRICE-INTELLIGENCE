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

import pytest  # noqa: E402

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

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


class EvaluationLeadAndBias(unittest.TestCase):
    """Phase A regression: the evaluator must use the issuing run's own data
    cutoff as the lead (never the window offset), flag a forecast issued after
    its target date, and report bias as actual minus predicted."""

    COMMODITY = "ZZTestLeadBias"
    MANDI = "ZZTestLeadMandi"
    TARGET = "2020-01-15"
    ORIGIN = "2020-01-14"

    def _cleanup(self, cur):
        cur.execute("DELETE FROM public.forecast_evaluations "
                    "WHERE commodity = %s", (self.COMMODITY,))
        cur.execute("DELETE FROM public.price_forecasts WHERE commodity = %s",
                    (self.COMMODITY,))
        cur.execute("DELETE FROM market_intel.mandi_prices WHERE commodity_name = %s",
                    (self.COMMODITY,))

    def test_lead_comes_from_data_cutoff_and_lookahead_is_flagged(self):
        import datetime as dt

        from app.forecasting.engine import evaluate_yesterday

        with connect() as conn, conn.cursor() as cur:
            self._cleanup(cur)
            for day, price in ((self.ORIGIN, 1000), (self.TARGET, 1200)):
                cur.execute(
                    """INSERT INTO market_intel.mandi_prices
                           (state_name, district_name, market_name,
                            commodity_name, variety, grade, arrival_date,
                            min_price, max_price, modal_price, source_file)
                       VALUES ('ZZTestState', 'ZZTestDistrict', %s, %s,
                               'Other', 'Local', %s, %s, %s, %s, 'ZZTest')""",
                    (self.MANDI, self.COMMODITY, day, price, price, price))
            # Honest row: one day of lead, but a stored window offset of 7.
            cur.execute(
                """INSERT INTO public.price_forecasts
                       (commodity, mandi, forecast_for_date, horizon_days,
                        forecast_price, model, data_cutoff_date, generated_at)
                   VALUES (%s, %s, %s, 7, 1000, 'seasonal_naive', %s,
                           %s::date + time '10:00')""",
                (self.COMMODITY, self.MANDI, self.TARGET, self.ORIGIN,
                 self.ORIGIN))
            # Look-ahead row: written two days after the date it "forecasts".
            cur.execute(
                """INSERT INTO public.price_forecasts
                       (commodity, mandi, forecast_for_date, horizon_days,
                        forecast_price, model, data_cutoff_date, generated_at)
                   VALUES (%s, %s, %s, 14, 900, 'seasonal_naive', '2020-01-08',
                           '2020-01-17 10:00')""",
                (self.COMMODITY, self.MANDI, self.TARGET))
            evaluate_yesterday(conn, dt.date.fromisoformat(self.TARGET))
            conn.commit()

            cur.execute(
                """SELECT horizon_days, lead_days, quality_flag, bias_pct,
                          direction_correct, forecast_generated_at
                     FROM public.forecast_evaluations
                    WHERE commodity = %s ORDER BY horizon_days""",
                (self.COMMODITY,))
            rows = cur.fetchall()
            self.assertEqual(len(rows), 2, f"expected 2 evaluations, got {rows}")
            honest, lookahead = rows
            self.assertEqual(honest[1], 1,
                             "lead_days must come from data_cutoff (1 day), "
                             f"not the stored horizon (7): {honest}")
            self.assertEqual(honest[2], "ok")
            self.assertAlmostEqual(float(honest[3]), (1200 - 1000) / 1200,
                                   places=6,
                                   msg="bias_pct must be actual minus predicted")
            self.assertTrue(honest[4])
            self.assertEqual(lookahead[2], "lookahead",
                             "a row generated after its target is not a forecast")
            self.assertIsNotNone(lookahead[5])
            self._cleanup(cur)
            conn.commit()

    def _insert_prices(self, cur, days_and_prices):
        for day, price in days_and_prices:
            cur.execute(
                """INSERT INTO market_intel.mandi_prices
                       (state_name, district_name, market_name,
                        commodity_name, variety, grade, arrival_date,
                        min_price, max_price, modal_price, source_file)
                   VALUES ('ZZTestState', 'ZZTestDistrict', %s, %s,
                           'Other', 'Local', %s, %s, %s, %s, 'ZZTest')""",
                (self.MANDI, self.COMMODITY, day, price, price, price))

    def test_bucket_follows_true_lead_not_requested_horizon(self):
        import datetime as dt

        from app.forecasting.engine import evaluate_yesterday

        with connect() as conn, conn.cursor() as cur:
            self._cleanup(cur)
            self._insert_prices(cur, ((self.ORIGIN, 1000),
                                      (self.TARGET, 1100)))
            # A 14-day window offset that actually scored at lead 1.
            cur.execute(
                """INSERT INTO public.price_forecasts
                       (commodity, mandi, forecast_for_date, horizon_days,
                        forecast_price, model, data_cutoff_date, generated_at)
                   VALUES (%s, %s, %s, 14, 1050, 'seasonal_naive', %s,
                           %s::date + time '10:00')""",
                (self.COMMODITY, self.MANDI, self.TARGET, self.ORIGIN,
                 self.ORIGIN))
            evaluate_yesterday(conn, dt.date.fromisoformat(self.TARGET))
            cur.execute(
                """SELECT horizon_days, lead_days, horizon_bucket
                     FROM public.forecast_evaluations WHERE commodity = %s""",
                (self.COMMODITY,))
            row = cur.fetchone()
            self.assertIsNotNone(row, "the honest row was not scored")
            self.assertEqual(row[1], 1, f"lead must be 1 day: {row}")
            self.assertEqual(
                row[2], "1-3",
                "bucket must follow the true lead (1 day), not the requested "
                f"horizon (14 days): {row}")
            self._cleanup(cur)
            conn.commit()

    def test_repair_is_a_dry_run_until_apply(self):
        from lab.eval_forensics import repair

        with connect() as conn, conn.cursor() as cur:
            # The CLI path repairs the whole table; the dry run must complete
            # unscoped and leave the live rows exactly as they are.
            dry_all = repair(conn, apply=False)
            self.assertFalse(dry_all["applied"])
            self.assertIsInstance(dry_all["joined_to_run"], int)
            self.assertIsInstance(dry_all["backfilled_without_run"], int)
            self._cleanup(cur)
            cur.execute(
                """INSERT INTO public.forecast_evaluations
                       (commodity, mandi, forecast_for_date, horizon_days, model,
                        forecast_price, actual_price, abs_error, origin_price,
                        actual_arrival_date)
                   VALUES (%s, %s, %s, 7, 'seasonal_naive', 1050, 1100, 50,
                           1000, %s)""",
                (self.COMMODITY, self.MANDI, self.TARGET, self.TARGET))
            dry = repair(conn, apply=False, commodity=self.COMMODITY)
            self.assertFalse(dry["applied"])
            cur.execute(
                """SELECT pct_error, direction_correct
                     FROM public.forecast_evaluations WHERE commodity = %s""",
                (self.COMMODITY,))
            unchanged = cur.fetchone()
            self.assertIsNone(unchanged[0], "the dry run wrote pct_error")
            self.assertIsNone(unchanged[1], "the dry run wrote direction")

            repair(conn, apply=True, commodity=self.COMMODITY)
            cur.execute(
                """SELECT pct_error, direction_correct, bias_pct
                     FROM public.forecast_evaluations WHERE commodity = %s""",
                (self.COMMODITY,))
            pct_error, direction, bias_pct = cur.fetchone()
            self.assertAlmostEqual(float(pct_error), 50 / 1100, places=6,
                                   msg="pct_error must be |actual-forecast|/actual")
            self.assertTrue(direction, "1200 >= 1000 and 1050 >= 1000 agree")
            self.assertAlmostEqual(float(bias_pct), 50 / 1100, places=6,
                                   msg="bias_pct must be actual minus predicted")
            self._cleanup(cur)
            conn.commit()

    def test_forecast_without_observed_price_is_not_scored(self):
        import datetime as dt

        from app.forecasting.engine import evaluate_yesterday

        unobserved = "2019-03-03"
        with connect() as conn, conn.cursor() as cur:
            self._cleanup(cur)
            cur.execute(
                """INSERT INTO public.price_forecasts
                       (commodity, mandi, forecast_for_date, horizon_days,
                        forecast_price, model, data_cutoff_date, generated_at)
                   VALUES (%s, %s, %s, 3, 1000, 'seasonal_naive', %s::date - 3,
                           %s::date - 3 + time '10:00')""",
                (self.COMMODITY, self.MANDI, unobserved, unobserved,
                 unobserved))
            evaluate_yesterday(conn, dt.date.fromisoformat(unobserved))
            cur.execute(
                """SELECT count(*) FROM public.forecast_evaluations
                    WHERE commodity = %s""", (self.COMMODITY,))
            self.assertEqual(
                cur.fetchone()[0], 0,
                "a forecast with no observed price must stay unscored, never "
                "scored against an imputed or zero price")
            self._cleanup(cur)
            conn.commit()


if __name__ == "__main__":
    unittest.main(verbosity=2)
