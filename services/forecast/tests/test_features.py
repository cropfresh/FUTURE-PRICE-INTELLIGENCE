"""Phase 2 feature-store tests.

Runs the REAL pipeline against the REAL dev DB (DATABASE_URL, port 5433)
inside a throwaway scope: every fixture row uses the synthetic commodity
'ZZTestCrop' / state 'ZZTestState', inserted into public.mandi_prices, built
through the Phase 1 foundation (build_masters + build_aggregates, scoped to
the synthetic commodity) and into features.price_features, then removed
again in tearDownClass — real data is never modified.

The leakage test is the critical one: build, mutate/DELETE all source rows
with arrival_date >= T_cut, rebuild (raw -> aggregates -> features), and
require every feature row with price_date < T_cut to be byte-identical.
"""

import datetime as dt
import os
import unittest

from app.phase1 import build_aggregates as p1_agg
from app.phase1 import build_masters as p1_masters
from features import build as fbuild
import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL
from features import calendar_seed, gate, spec

# Same default as app.config: the permanent dev DB on port 5433.
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgres://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel")

COMMODITY = "ZZTestCrop"
STATE = "ZZTestState"
M1, M2, M3 = "ZZTestM1", "ZZTestM2", "ZZTestM3"
D1, D2 = "ZZFeatureDistrict1", "ZZFeatureDistrict2"
SOURCE = "phase2-test-only"


def _d(y, m, day):
    return dt.date(y, m, day)


# M1: hand-checkable gap series (Jan 2026) + dup/festival/FY rows.
M1_ROWS = [
    # (mandi, district, date, price, variety, grade, ingested_at)
    (M1, D1, _d(2026, 1, 1), 100, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 2), 101, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 3), 102, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 7), 106, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 8), 107, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 9), 108, None, None, _d(2026, 2, 1)),
    (M1, D1, _d(2026, 1, 10), 109, None, None, _d(2026, 2, 1)),
    # FY boundary rows (Mar 31 / Apr 1)
    (M1, D1, _d(2026, 3, 31), 175, None, None, _d(2026, 4, 1)),
    (M1, D1, _d(2026, 4, 1), 176, None, None, _d(2026, 4, 2)),
    # festival rows (Diwali 2026-11-08 national)
    (M1, D1, _d(2026, 11, 8), 300, None, None, _d(2026, 11, 9)),
    (M1, D1, _d(2026, 11, 11), 301, None, None, _d(2026, 11, 12)),
    # far-from-any-festival row (Jul 1 2026: prev Bakrid 34d, next Aug 15 45d)
    (M1, D1, _d(2026, 7, 1), 310, None, None, _d(2026, 8, 1)),
    # duplicate resolution: same mandi+date, two ingests
    (M1, D1, _d(2026, 2, 20), 555, "old-ingest", "A", _d(2020, 1, 1)),
    (M1, D1, _d(2026, 2, 20), 444, "new-ingest", "B", _d(2030, 1, 1)),
]
# M2: dense daily ramp Feb 2026 (exact trailing-window expectations).
M2_ROWS = [
    (M2, D1, _d(2026, 2, 1) + dt.timedelta(days=i), 200 + i,
     None, None, _d(2026, 3, 1))
    for i in range(33)  # Feb 1 .. Mar 5
]
# M3: sparse neighbour series (different district, geocoded, near M2).
M3_ROWS = [
    (M3, D2, _d(2026, 2, 20), 300, None, None, _d(2026, 3, 1)),
    (M3, D2, _d(2026, 2, 21), 301, None, None, _d(2026, 3, 1)),
    (M3, D2, _d(2026, 2, 22), 302, None, None, _d(2026, 3, 1)),
]
ALL_ROWS = M1_ROWS + M2_ROWS + M3_ROWS

T_CUT = _d(2026, 2, 15)  # leakage cut: perturb/delete sources >= this date

# Weather fixtures (REQ-17): district D1 rows win for M1/M2 (district D1);
# M3 (district D2, no district rows) falls back to the state series.
# No weather obs_date falls on an origin date (Jan 4-6 are M1's gap days,
# June 2025/2026 has no origins), so a lag-0 fault only fires on a plant.
WEATHER_SOURCE = "phase2-test-only"
WEATHER_ROWS = (
    [("state", STATE, _d(2026, 1, d), 1.0, 20.0, 10.0) for d in range(1, 11)]
    + [("state", STATE, _d(2026, 2, d), 2.0, 25.0, 15.0) for d in range(1, 11)]
    + [("district", D1, _d(2026, 1, d), 5.0, 40.0, 30.0) for d in (4, 5, 6)]
    + [("district", D1, _d(2025, 6, d), 2.0, 32.0, 22.0) for d in range(1, 31)]
    + [("district", D1, _d(2026, 6, d), 4.0, 38.0, 26.0) for d in range(1, 31)]
)
# Futures fixtures (REQ-18): symbol ZZCROP maps explicitly to ZZTestCrop.
FUT_SYMBOL = "ZZCROP"
FUTURES_ROWS = [
    # (commodity, trade_date, contract_expiry, price, days_to_expiry)
    # trade Jan 6 (M1 gap day, not an origin): two contracts -> curve slope
    (FUT_SYMBOL, _d(2026, 1, 6), _d(2026, 2, 5), 110, 30),
    (FUT_SYMBOL, _d(2026, 1, 6), _d(2026, 4, 5), 121, 89),
    # trade Jan 11 (not an origin): single contract -> slope NULL
    (FUT_SYMBOL, _d(2026, 1, 11), _d(2026, 2, 20), 115, 40),
]


def _insert_weather_futures(c):
    c.execute("DELETE FROM features.weather_daily WHERE region_name IN (%s, %s)",
              (STATE, D1))
    for rtype, rname, obs, rain, tmax, tmin in WEATHER_ROWS:
        c.execute(
            """INSERT INTO features.weather_daily
                 (region_type, region_name, obs_date, rainfall_mm,
                  temp_max_c, temp_min_c, source)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (rtype, rname, obs, rain, tmax, tmin, WEATHER_SOURCE))
    c.execute("DELETE FROM features.futures_daily WHERE commodity=%s", (FUT_SYMBOL,))
    for commodity, trade, expiry, price, dte in FUTURES_ROWS:
        c.execute(
            """INSERT INTO features.futures_daily
                 (commodity, trade_date, contract_expiry, price,
                  days_to_expiry, source)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (commodity, trade, expiry, price, dte, WEATHER_SOURCE))
    c.execute(
        """INSERT INTO features.futures_commodity_map (market_symbol, commodity_name)
           VALUES (%s, %s)
           ON CONFLICT (market_symbol) DO UPDATE
           SET commodity_name = EXCLUDED.commodity_name""",
        (FUT_SYMBOL, COMMODITY))


class FeatureStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from app.db import connect

            cls.conn = connect()
        except Exception as e:  # pragma: no cover - dev DB absent
            raise unittest.SkipTest(f"dev DB unreachable: {e}")
        cls._insert_fixtures()
        # Phase 1 foundation first: canonical masters (upsert, additive) and
        # the daily aggregates the feature build reads (scoped delete+insert
        # for the synthetic commodity only).
        p1_masters.run(cls.conn, commodity=COMMODITY)
        p1_agg.run(cls.conn, commodity=COMMODITY)
        cls.summary = fbuild.build(cls.conn, commodities=[COMMODITY],
                                   states=[STATE], log=lambda m: None)

    @classmethod
    def tearDownClass(cls):
        c = cls.conn
        cid = c.execute(
            "SELECT commodity_id FROM public.commodity_master "
            "WHERE commodity_norm = 'zztestcrop'").fetchone()
        test_cids = [cid[0]] if cid else []
        if test_cids:
            c.execute("DELETE FROM features.price_features WHERE commodity_id = ANY(%s)",
                      (test_cids,))
            c.execute("DELETE FROM public.daily_mandi_price_aggregates "
                      "WHERE commodity_id = ANY(%s)", (test_cids,))
            c.execute("DELETE FROM features.crop_calendar WHERE commodity_id = ANY(%s)",
                      (test_cids,))
        c.execute("DELETE FROM features.mandi_neighbours "
                  "WHERE mandi_id IN (SELECT mandi_id FROM public.mandi_master "
                                     "WHERE mandi_name LIKE 'ZZTest%') "
                     "OR neighbour_id IN (SELECT mandi_id FROM public.mandi_master "
                                          "WHERE mandi_name LIKE 'ZZTest%')")
        c.execute("DELETE FROM public.mandi_master WHERE mandi_name LIKE 'ZZTest%'")
        c.execute("DELETE FROM public.district_master WHERE district_name LIKE 'ZZFeatureDistrict%'")
        c.execute("DELETE FROM public.state_master WHERE state_norm LIKE 'zzteststate%'")
        c.execute("DELETE FROM market_intel.calendar_gaps WHERE commodity_name=%s",
                  (COMMODITY,))
        c.execute("DELETE FROM market_intel.msp_series WHERE commodity=%s",
                  (COMMODITY,))
        c.execute("DELETE FROM features.weather_daily WHERE region_name IN (%s, %s)",
                  (STATE, D1))
        c.execute("DELETE FROM features.futures_daily WHERE commodity=%s",
                  (FUT_SYMBOL,))
        c.execute("DELETE FROM features.futures_commodity_map WHERE market_symbol=%s",
                  (FUT_SYMBOL,))
        # cascades to public.commodity_alias + commodity_mandi_data_quality
        c.execute("DELETE FROM public.commodity_master WHERE commodity_norm LIKE 'zztestcrop%'")
        c.execute("DELETE FROM market_intel.mandi_prices WHERE commodity_name=%s "
                  "OR state_name=%s", (COMMODITY, STATE))
        c.execute("DELETE FROM public.mandi_prices WHERE commodity=%s OR state=%s",
                  (COMMODITY, STATE))
        c.execute("DELETE FROM public.mandi_geo WHERE state=%s", (STATE,))
        c.execute("DELETE FROM public.location_alias WHERE state_name=%s "
                  "OR raw_name LIKE 'ZZTest%%' OR raw_name LIKE 'ZZFeatureDistrict%%'",
                  (STATE,))
        c.close()

    # -------------------------------------------------- fixtures
    @classmethod
    def _insert_fixtures(cls):
        c = cls.conn
        c.execute("DELETE FROM market_intel.mandi_prices WHERE commodity_name=%s",
                  (COMMODITY,))
        c.execute("DELETE FROM public.mandi_prices WHERE commodity=%s", (COMMODITY,))
        for mandi, district, date, price, variety, grade, ingested in ALL_ROWS:
            # Canonical store drives Phase 1 masters/aggregates (story 1.5);
            # the legacy row stays for features.build raw variety/grade/ingested_at.
            c.execute(
                """INSERT INTO market_intel.mandi_prices
                     (commodity_name, market_name, state_name, district_name,
                      arrival_date, modal_price, min_price, max_price,
                      variety, grade, source_file, loaded_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())""",
                (COMMODITY, mandi, STATE, district, date, price,
                 price, price, variety, grade, SOURCE))
            c.execute(
                """INSERT INTO public.mandi_prices
                     (commodity, mandi, state, district, arrival_date,
                      modal_price, min_price, max_price, variety, grade,
                      source, ingested_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (COMMODITY, mandi, STATE, district, date, price,
                 price, price, variety, grade, SOURCE, ingested))
        # geometry for M2/M3 only — M1 stays ungeoed on purpose
        c.execute("DELETE FROM public.mandi_geo WHERE state=%s", (STATE,))
        for mandi, district, lat, lon in ((M2, D1, 12.90, 77.50),
                                          (M3, D2, 12.95, 77.55)):
            c.execute(
                """INSERT INTO public.mandi_geo (mandi, state, district, lat, lon,
                                                 matched_on, matched_at)
                   VALUES (%s, %s, %s, %s, %s, 'phase2-test-only', now())""",
                (mandi, STATE, district, lat, lon))
        # gap ledger fixture: Jan 4..6 2026 missing from M1's series
        c.execute("DELETE FROM market_intel.calendar_gaps WHERE commodity_name=%s",
                  (COMMODITY,))
        c.execute(
            """INSERT INTO market_intel.calendar_gaps
                 (state_name, district_name, market_name, commodity_name,
                  gap_start, gap_end, gap_days, gap_class, evidence,
                  feed_days_covered, run_id, computed_at)
               VALUES (%s, %s, %s, %s, %s, %s, 3, 'ingest_gap',
                       'phase2-test-only', 0, 'phase2-test-only', now())""",
            (STATE, D1, M1, COMMODITY, _d(2026, 1, 4), _d(2026, 1, 6)))
        # MSP fixture: floor 100 INR/qtl covering 2026-01-01..2026-03-31
        c.execute("DELETE FROM market_intel.msp_series WHERE commodity=%s",
                  (COMMODITY,))
        c.execute(
            """INSERT INTO market_intel.msp_series
                 (commodity, marketing_year, crop_season, msp_inr_qtl,
                  effective_from, effective_to, source, ingested_at)
               VALUES (%s, '2025-26', 'test', 100, %s, %s,
                       'phase2-test-only', now())""",
            (COMMODITY, _d(2026, 1, 1), _d(2026, 3, 31)))
        _insert_weather_futures(c)

    @classmethod
    def _rebuild(cls, **kw):
        # raw -> Phase 1 aggregates -> features (the full Phase 2 pipeline)
        p1_agg.run(cls.conn, commodity=COMMODITY)
        return fbuild.build(cls.conn, commodities=[COMMODITY], states=[STATE],
                            log=lambda m: None, **kw)

    def _feature_rows(self, mandi_names=None, max_date=None):
        # dict rows, generated_at excluded (it changes on every rebuild)
        rows = self._q("""SELECT f.*, m.mandi_name FROM features.price_features f
                 JOIN public.mandi_master m ON m.mandi_id = f.mandi_id
                 WHERE f.commodity_id = (
                     SELECT commodity_id FROM public.commodity_master
                     WHERE commodity_norm = 'zztestcrop')""")
        rows = [{k: v for k, v in r.items() if k != "generated_at"}
                for r in rows]
        if mandi_names:
            rows = [r for r in rows if r["mandi_name"] in mandi_names]
        if max_date:
            rows = [r for r in rows if r["price_date"] < max_date]
        rows.sort(key=lambda r: (r["mandi_name"], r["price_date"]))
        return rows

    def _q(self, sql, params=None):
        cur = self.conn.execute(sql, params or [])
        cols = [d.name for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]

    def _row(self, mandi, date):
        r = self._q("""SELECT f.* FROM features.price_features f
               JOIN public.mandi_master m ON m.mandi_id = f.mandi_id
               WHERE f.commodity_id = (SELECT commodity_id FROM public.commodity_master
                                       WHERE commodity_norm = 'zztestcrop')
                 AND m.mandi_name=%s AND f.price_date=%s""",
                    [mandi, date])
        self.assertTrue(r, f"no feature row for {mandi} {date}")
        return r[0]

    # -------------------------------------------------- tests
    def test_01_row_only_on_observed_dates(self):
        n = self.conn.execute(
            """SELECT count(*) FROM features.price_features f
               WHERE f.commodity_id = (SELECT commodity_id FROM public.commodity_master
                                       WHERE commodity_norm = 'zztestcrop')"""
        ).fetchone()[0]
        expected = len({(r[0], r[2]) for r in ALL_ROWS})  # (mandi, date)
        self.assertEqual(n, expected)

    def test_02_trailing_gap_windows_exact(self):
        # hand-computed trailing windows over the M1 gap series
        cases = [
            (_d(2026, 1, 8), 102.25, 4),   # [Jan1,Jan7] -> 100,101,102,106
            (_d(2026, 1, 9), 104.0, 4),    # [Jan2,Jan8] -> 101,102,106,107
            (_d(2026, 1, 10), 105.75, 4),  # [Jan3,Jan9] -> 102,106,107,108
        ]
        for t, mean, cnt in cases:
            row = self._row(M1, t)
            self.assertAlmostEqual(float(row["roll_mean_7d"]), mean, places=6)
            self.assertEqual(row["obs_count_7d"], cnt)

    def test_03_min_periods_null(self):
        # M1 Jan 1: window [T-7,T-1] has zero obs -> mean NULL, count 0;
        # M1 Jan 2: one obs -> below min_periods(3) -> NULL
        for t in (_d(2026, 1, 1), _d(2026, 1, 2)):
            row = self._row(M1, t)
            self.assertIsNone(row["roll_mean_7d"])
        self.assertEqual(self._row(M1, _d(2026, 1, 2))["obs_count_7d"], 1)

    def test_04_std_min_max(self):
        row = self._row(M1, _d(2026, 1, 9))  # window [Jan2,Jan8]: 101,102,106,107
        import statistics
        self.assertAlmostEqual(float(row["roll_std_7d"]),
                               statistics.stdev([101, 102, 106, 107]), places=6)
        self.assertAlmostEqual(float(row["roll_min_7d"]), 101, places=6)
        self.assertAlmostEqual(float(row["roll_max_7d"]), 107, places=6)
        # 30d window at Jan 9 has 4 obs < min_periods(30) -> NULL by design
        self.assertIsNone(row["roll_std_30d"])
        # M2 dense ramp at Mar 3 (i=30): 30d window [Jan31..Mar2] holds the
        # 30 observed values 200..229 -> std and mean both computed
        row2 = self._row(M2, _d(2026, 3, 3))
        self.assertAlmostEqual(float(row2["roll_std_30d"]),
                               statistics.stdev(range(200, 230)), places=6)
        self.assertAlmostEqual(float(row2["roll_mean_30d"]), 214.5, places=6)

    def test_05_daily_ramp_exact(self):
        # M2 ramp: price(T) = 200+i; T-1 observed the day before.
        # roll_mean_7d at T = mean(prices T-7..T-1) = (200+i-7 .. 200+i-1)
        for i in (20, 30):  # Feb 21, Mar 3
            t = _d(2026, 2, 1) + dt.timedelta(days=i)
            row = self._row(M2, t)
            expected_mean = sum(200 + i - k for k in range(1, 8)) / 7
            self.assertAlmostEqual(float(row["roll_mean_7d"]), expected_mean, places=6)
            self.assertEqual(row["obs_count_7d"], 7)
            self.assertAlmostEqual(float(row["price_lag_1d"]), 200 + i - 1, places=6)
            self.assertAlmostEqual(float(row["price_lag_7d"]), 200 + i - 7, places=6)
            self.assertAlmostEqual(float(row["price_change_pct_7d"]),
                                   (200 + i - 1 - (200 + i - 7)) / (200 + i - 7),
                                   places=6)

    def test_06_lags_gap_isolated(self):
        # M1 Feb 20 (observed): prior obs was Jan 10 -> 41-day gap.
        # price_lag_1d (Feb 19) and price_lag_3d (Feb 17) missing -> NULL
        row = self._row(M1, _d(2026, 2, 20))
        self.assertIsNone(row["price_lag_1d"])
        self.assertIsNone(row["price_lag_3d"])
        self.assertEqual(row["days_since_last_obs"], 41)
        self.assertAlmostEqual(float(row["last_known_price"]), 109, places=6)
        # Jul 1 row: last obs = Apr 1 (176); Apr 1 is 91 days before Jul 1
        row = self._row(M1, _d(2026, 7, 1))
        self.assertAlmostEqual(float(row["last_known_price"]), 176, places=6)
        self.assertEqual(row["days_since_last_obs"], 91)
        # Mar 31 row: last obs = Feb 20 dup median (Phase 1 aggregates:
        # median of the day's rows (555, 444) = 499.5); variety comes from
        # the latest-ingest raw row of that day
        row = self._row(M1, _d(2026, 3, 31))
        self.assertAlmostEqual(float(row["last_known_price"]), 499.5, places=6)
        self.assertEqual(row["variety_last"], "new-ingest")
        self.assertEqual(row["grade_last"], "B")
        self.assertEqual(row["days_since_last_obs"], 39)

    def test_07_duplicate_resolution_upstream(self):
        # duplicates are resolved by Phase 1 BEFORE the feature build:
        # the Feb 20 aggregate is the median of (555, 444) with count 2
        agg = self.conn.execute(
            """SELECT a.modal_price, a.observation_count
               FROM public.daily_mandi_price_aggregates a
               JOIN public.mandi_master m ON m.mandi_id = a.mandi_id
               WHERE a.commodity_id = (SELECT commodity_id FROM public.commodity_master
                                       WHERE commodity_norm = 'zztestcrop')
                 AND m.mandi_name=%s AND a.price_date=%s""",
            (M1, _d(2026, 2, 20))).fetchone()
        self.assertEqual(agg[1], 2)
        self.assertAlmostEqual(float(agg[0]), 499.5, places=6)

    def test_08_state_pooled(self):
        # M2 Feb 21 (observed): window [Feb14..Feb20]: M1 has Feb20 (499.5
        # median of the dup day), M2 has Feb14..Feb20 (213..219), M3 Feb20 (300)
        row = self._row(M2, _d(2026, 2, 21))
        m2_feb = [200 + i for i in range(13, 20)]  # Feb 14..20
        expected = (499.5 + sum(m2_feb) + 300) / (1 + len(m2_feb) + 1)
        self.assertAlmostEqual(float(row["state_roll_mean_7d"]), expected, places=6)
        self.assertEqual(row["state_obs_count_7d"], 1 + len(m2_feb) + 1)
        self.assertEqual(row["state_mandis_reporting_7d"], 3)

    def test_09_neighbour_features(self):
        # M2 <-> M3 are neighbours; M1 is ungeoed -> NULL nbr features
        row = self._row(M2, _d(2026, 2, 21))
        self.assertAlmostEqual(float(row["nbr_price_mean_7d"]), 300.0, places=6)
        self.assertEqual(row["nbr_obs_count_7d"], 1)
        m1 = self._row(M1, _d(2026, 2, 20))
        self.assertIsNone(m1["nbr_price_mean_7d"])
        self.assertIsNone(m1["nbr_obs_count_7d"])

    def test_10_seasonality_calendar(self):
        r1 = self._row(M1, _d(2026, 3, 31))
        self.assertEqual(r1["fin_year"], 2025)
        self.assertEqual(r1["fin_month"], 12)
        r2 = self._row(M1, _d(2026, 4, 1))
        self.assertEqual(r2["fin_year"], 2026)
        self.assertEqual(r2["fin_month"], 1)
        # 2026-04-01 is a Wednesday (dow=3, Sun=0)
        self.assertEqual(r2["dow"], 3)
        self.assertEqual(r2["month"], 4)
        self.assertEqual(r2["quarter"], 2)

    def test_11_festival_features(self):
        r = self._row(M1, _d(2026, 11, 8))  # Diwali
        self.assertTrue(r["is_national_festival_3d"])
        self.assertEqual(r["days_to_next_festival"], 0)
        self.assertEqual(r["days_since_prev_festival"], 0)
        self.assertFalse(r["is_state_festival_3d"])  # ZZTestState has none
        r2 = self._row(M1, _d(2026, 11, 11))
        self.assertEqual(r2["days_since_prev_festival"], 3)
        self.assertTrue(r2["is_national_festival_3d"])
        # far from any festival -> NULLs, not zeros (Jul 1 2026: prev Bakrid
        # May 28 is 34 days back, next national fest Aug 15 is 45 days ahead)
        r3 = self._row(M1, _d(2026, 7, 1))
        self.assertIsNone(r3["days_to_next_festival"])
        self.assertIsNone(r3["days_since_prev_festival"])
        self.assertFalse(r3["is_national_festival_3d"])

    def test_12_crop_flags_unknown_commodity(self):
        row = self._row(M1, _d(2026, 1, 8))
        self.assertFalse(row["crop_calendar_known"])
        self.assertFalse(row["is_sowing_season"])
        self.assertFalse(row["is_harvest_season"])
        self.assertFalse(row["is_marketing_window"])

    def test_13_crop_calendar_seed_rows(self):
        n = self.conn.execute(
            """SELECT count(*) FROM features.crop_calendar cc
               JOIN public.commodity_master dc ON dc.commodity_id = cc.commodity_id
               WHERE dc.commodity_norm IN ('tomato', 'ragi(finger millet)',
                                           'onion', 'potato')""").fetchone()[0]
        self.assertGreaterEqual(n, 9)

    def test_14_dormant_families(self):
        row = self._row(M1, _d(2026, 1, 8))
        self.assertTrue(row["arrivals_missing_7d"])
        # rain_7d/30d and tmax/tmin are computed since story 2.3 (v4); these
        # families stay dormant (no agreed source or threshold)
        for col in ("arrivals_last", "arrivals_avg_7d", "arrivals_avg_30d",
                    "arrivals_pct_change_7d", "arrivals_vol_30d",
                    "rh_mean_pct", "rain_growing_mm", "rain_harvest_mm",
                    "extreme_rain_flag", "extreme_heat_flag",
                    "mandi_type"):
            self.assertIsNone(row[col], col)

    def test_15_metadata_complete(self):
        n_meta = self.conn.execute(
            "SELECT count(*) FROM features.feature_metadata").fetchone()[0]
        self.assertEqual(n_meta, len(spec.FEATURE_SPECS))
        spot = self.conn.execute(
            """SELECT definition FROM features.feature_metadata
               WHERE feature_name='price_lag_1d'""").fetchone()
        self.assertIn("T-1", spot[0])

    def test_16_leakage_perturb_future(self):
        before = self._feature_rows(max_date=T_CUT)
        self.assertGreater(len(before), 0)
        c = self.conn
        c.execute(
            """UPDATE market_intel.mandi_prices SET modal_price = 999999
               WHERE commodity_name=%s AND arrival_date >= %s""",
            (COMMODITY, T_CUT))
        try:
            self._rebuild()
            after_update = self._feature_rows(max_date=T_CUT)
            self.assertEqual(before, after_update)
            c.execute(
                """DELETE FROM market_intel.mandi_prices
                   WHERE commodity_name=%s AND arrival_date >= %s""",
                (COMMODITY, T_CUT))
            self._rebuild()
            after_delete = self._feature_rows(max_date=T_CUT)
            self.assertEqual(before, after_delete)
        finally:
            # restore the fixture rows deleted above, keep state consistent
            self._insert_fixtures()
            self._rebuild()

    def test_17_idempotent_rebuild(self):
        before = self._feature_rows()
        self._rebuild()
        after = self._feature_rows()
        self.assertEqual(len(before), len(after))
        self.assertEqual(before, after)

    def test_18_schema_matches_spec(self):
        cols = {r[0] for r in self.conn.execute(
            """SELECT column_name FROM information_schema.columns
               WHERE table_schema='features' AND table_name='price_features'""")}
        expected = set(spec.KEY_COLUMNS) | set(spec.feature_columns())
        self.assertEqual(cols, expected)

    def test_19_temporal_split(self):
        s = spec.temporal_split("2020-01-01", "2020-12-31")
        self.assertLess(s["train_end"], s["val_start"])
        self.assertLess(s["val_end"], s["test_start"])
        self.assertEqual(s["test_end"], dt.date(2020, 12, 31))
        with self.assertRaises(ValueError):
            spec.temporal_split("2020-01-01", "2020-12-31", train_end="2020-06-01")
        with self.assertRaises(ValueError):
            spec.temporal_split("2020-12-31", "2020-01-01")

    def test_20_no_modality_beyond_observed_dates(self):
        # every feature row's price_date must be an observed aggregate date
        n_orphan = self.conn.execute(
            """SELECT count(*) FROM features.price_features f
               WHERE f.commodity_id = (SELECT commodity_id FROM public.commodity_master
                                       WHERE commodity_norm = 'zztestcrop')
                 AND NOT EXISTS (SELECT 1 FROM public.daily_mandi_price_aggregates a
                                 WHERE a.commodity_id = f.commodity_id
                                   AND a.mandi_id = f.mandi_id
                                   AND a.price_date = f.price_date)"""
        ).fetchone()[0]
        self.assertEqual(n_orphan, 0)


    def test_21_rolling_median_and_momentum(self):
        # M1 Jan 9: window [Jan2..Jan8] = 101,102,106,107 -> median 104
        self.assertAlmostEqual(
            float(self._row(M1, _d(2026, 1, 9))["roll_median_7d"]), 104.0, places=6)
        # M2 ramp Mar 3 (i=30): [Feb24..Mar2] = 223..229 -> median 226
        row = self._row(M2, _d(2026, 3, 3))
        self.assertAlmostEqual(float(row["roll_median_7d"]), 226.0, places=6)
        self.assertAlmostEqual(
            float(row["momentum_14_30"]),
            (float(row["roll_mean_14d"]) - float(row["roll_mean_30d"]))
            / float(row["roll_mean_30d"]), places=6)
        self.assertAlmostEqual(float(row["price_change_pct_14d"]),
                               (229 - 216) / 216, places=6)
        self.assertAlmostEqual(float(row["price_change_pct_30d"]),
                               (229 - 200) / 200, places=6)
        # lag 21 exists and is NULL only when that exact day was not observed
        self.assertAlmostEqual(float(row["price_lag_21d"]), 209.0, places=6)

    def test_22_dow_indicators(self):
        r = self._row(M1, _d(2026, 4, 1))  # Wednesday
        self.assertTrue(r["dow_wed"])
        for col in ("dow_mon", "dow_tue", "dow_thu", "dow_fri", "dow_sat",
                    "is_weekend"):
            self.assertFalse(r[col], col)
        s = self._row(M1, _d(2026, 1, 10))  # Saturday
        self.assertTrue(s["dow_sat"])
        self.assertTrue(s["is_weekend"])
        self.assertFalse(s["dow_mon"])

    def test_23_peak_and_festival_windows(self):
        r = self._row(M1, _d(2026, 11, 8))  # Diwali itself
        self.assertTrue(r["festival_lead_7d"])
        self.assertTrue(r["festival_lag_7d"])
        lag_only = self._row(M1, _d(2026, 11, 11))
        self.assertTrue(lag_only["festival_lag_7d"])
        self.assertFalse(lag_only["festival_lead_7d"])
        far = self._row(M1, _d(2026, 7, 1))
        self.assertFalse(far["festival_lead_7d"])
        self.assertFalse(far["festival_lag_7d"])
        # no crop_calendar row for the synthetic crop: explicit false, not NULL
        self.assertFalse(far["is_peak_window"])
        n_seeded, n_peak = self.conn.execute(
            """SELECT count(*), count(*) FILTER (WHERE cardinality(peak_months) > 0)
               FROM features.crop_calendar cc
               JOIN public.commodity_master dc USING (commodity_id)
               WHERE dc.commodity_norm IN ('tomato', 'ragi(finger millet)',
                                           'onion', 'potato')"""
        ).fetchone()
        self.assertGreater(n_seeded, 0)
        self.assertEqual(n_peak, n_seeded)

    def test_24_run_provenance(self):
        run = self.conn.execute(
            """SELECT run_id, feature_version, date_start, date_end, rows_written,
                      feature_count, chunk_count, missingness
               FROM features.feature_runs
               WHERE feature_version = %s AND rows_written > 0
               ORDER BY run_id DESC LIMIT 1""", (spec.FEATURE_VERSION,)).fetchone()
        self.assertIsNotNone(run, "no completed feature_runs row")
        run_id, version, ds, de, rows, nfeat, chunks, miss = run
        self.assertEqual(version, spec.FEATURE_VERSION)
        self.assertEqual(nfeat, len(spec.FEATURE_SPECS))
        self.assertGreater(rows, 0)
        self.assertGreaterEqual(chunks, 1)
        self.assertIsNotNone(ds)
        self.assertIsNotNone(de)
        self.assertLessEqual(ds, de)
        self.assertGreater(miss["rows"], 0)
        self.assertIn("price_lag_1d", miss["null_fraction"])
        self.assertIn("state_pooled", miss["by_group"])
        # every metadata row is stamped with the build that last wrote it
        max_run, max_stamp = self.conn.execute(
            """SELECT (SELECT max(run_id) FROM features.feature_runs),
                      (SELECT max(last_run_id) FROM features.feature_metadata)"""
        ).fetchone()
        self.assertIsNotNone(max_stamp)
        self.assertEqual(max_stamp, max_run)

    def test_25_observation_density(self):
        dense = self._row(M2, _d(2026, 3, 5))
        self.assertEqual(dense["obs_count_30d"], 30)
        self.assertAlmostEqual(float(dense["obs_density_30d"]), 1.0, places=6)
        sparse = self._row(M3, _d(2026, 2, 22))
        self.assertEqual(sparse["obs_count_30d"], 2)
        self.assertAlmostEqual(float(sparse["obs_density_30d"]), 2 / 30, places=6)
        self.assertEqual(sparse["days_since_last_obs"], 1)

    def test_26_state_return(self):
        # current [Feb14..Feb20] vs baseline [Feb7..Feb13] (M2 ramp: mean 209)
        row = self._row(M2, _d(2026, 2, 21))
        self.assertIsNotNone(row["state_ret_7d"])
        self.assertAlmostEqual(
            float(row["state_ret_7d"]),
            (float(row["state_roll_mean_7d"]) - 209.0) / 209.0, places=6)
        self.assertIsNone(row["state_ret_30d"])  # baseline needs 10 obs

    def test_27_days_to_month_end(self):
        self.assertEqual(self._row(M1, _d(2026, 1, 1))["days_to_month_end"], 30)
        self.assertEqual(self._row(M1, _d(2026, 1, 10))["days_to_month_end"], 21)
        self.assertEqual(self._row(M1, _d(2026, 3, 31))["days_to_month_end"], 0)
        self.assertEqual(self._row(M1, _d(2026, 4, 1))["days_to_month_end"], 29)
        self.assertEqual(self._row(M1, _d(2026, 2, 20))["days_to_month_end"], 8)

    def test_28_gap_age_days(self):
        # gap fixture ends 2026-01-06: age counts from the day after gap_end
        self.assertIsNone(self._row(M1, _d(2026, 1, 1))["gap_age_days"])
        self.assertIsNone(self._row(M1, _d(2026, 1, 3))["gap_age_days"])
        self.assertEqual(self._row(M1, _d(2026, 1, 7))["gap_age_days"], 1)
        self.assertEqual(self._row(M1, _d(2026, 1, 10))["gap_age_days"], 4)
        self.assertEqual(self._row(M1, _d(2026, 4, 1))["gap_age_days"],
                         (_d(2026, 4, 1) - _d(2026, 1, 6)).days)
        # other series (M2) have no ledger row: NULL, never zero
        self.assertIsNone(self._row(M2, _d(2026, 2, 10))["gap_age_days"])

    def test_29_future_gap_row_leaks_not(self):
        before = self._feature_rows(max_date=T_CUT)
        c = self.conn
        c.execute(
            """INSERT INTO market_intel.calendar_gaps
                 (state_name, district_name, market_name, commodity_name,
                  gap_start, gap_end, gap_days, gap_class, evidence,
                  feed_days_covered, run_id, computed_at)
               VALUES (%s, %s, %s, %s, %s, %s, 1, 'ingest_gap',
                       'phase2-test-only', 0, 'phase2-test-only-future', now())""",
            (STATE, D1, M1, COMMODITY, _d(2026, 2, 20), _d(2026, 2, 20)))
        try:
            self._rebuild()
            after = self._feature_rows(max_date=T_CUT)
            self.assertEqual(before, after)
        finally:
            c.execute("DELETE FROM market_intel.calendar_gaps WHERE run_id=%s",
                      ("phase2-test-only-future",))
            self._rebuild()

    def test_30_arrivals_presence(self):
        # fixtures carry no arrivals: flag false and quantity NULL (never zero)
        rows = self._feature_rows()
        self.assertTrue(rows)
        for r in rows:
            self.assertFalse(r["arrivals_present"])
            self.assertIsNone(r["arrivals_last"])
        c = self.conn
        cid = c.execute("SELECT commodity_id FROM public.commodity_master "
                        "WHERE commodity_norm = 'zztestcrop'").fetchone()[0]
        mid = c.execute("SELECT mandi_id FROM public.mandi_master "
                        "WHERE mandi_name = %s", (M1,)).fetchone()[0]
        try:
            # positive case: one observed arrival on 2026-01-02 -> present at T=Jan3
            p1_agg.run(c, commodity=COMMODITY)
            c.execute(
                """UPDATE public.daily_mandi_price_aggregates
                   SET arrival_quantity = 42
                   WHERE commodity_id=%s AND mandi_id=%s AND price_date=%s""",
                (cid, mid, _d(2026, 1, 2)))
            fbuild.build(c, commodities=[COMMODITY], states=[STATE], log=lambda m: None)
            got = self._row(M1, _d(2026, 1, 3))
            self.assertTrue(got["arrivals_present"])
            self.assertAlmostEqual(float(got["arrivals_last"]), 42.0, places=6)
            first = self._row(M1, _d(2026, 1, 2))  # T-1 = Jan 1 has no arrival
            self.assertFalse(first["arrivals_present"])
            self.assertIsNone(first["arrivals_last"])
        finally:
            c.execute(
                """UPDATE public.daily_mandi_price_aggregates
                   SET arrival_quantity = NULL
                   WHERE commodity_id=%s AND mandi_id=%s""", (cid, mid))
            self._rebuild()

    def test_31_msp_floor_and_ratio(self):
        # fixture floor 100 INR/qtl covers 2026-01-01..2026-03-31
        r = self._row(M1, _d(2026, 1, 2))  # prior price Jan 1 = 100
        self.assertAlmostEqual(float(r["msp_floor_inr_qtl"]), 100.0, places=6)
        self.assertAlmostEqual(float(r["price_to_msp_ratio"]), 1.0, places=6)
        first = self._row(M1, _d(2026, 1, 1))  # no prior price: floor yes, ratio NULL
        self.assertAlmostEqual(float(first["msp_floor_inr_qtl"]), 100.0, places=6)
        self.assertIsNone(first["price_to_msp_ratio"])
        r = self._row(M1, _d(2026, 1, 7))  # prior price Jan 3 = 102
        self.assertAlmostEqual(float(r["msp_floor_inr_qtl"]), 100.0, places=6)
        self.assertAlmostEqual(float(r["price_to_msp_ratio"]), 1.02, places=6)
        r = self._row(M2, _d(2026, 3, 5))  # prior price Mar 4 = 231
        self.assertAlmostEqual(float(r["price_to_msp_ratio"]), 2.31, places=6)
        # outside the effective window: no floor, no ratio even with a price
        off = self._row(M1, _d(2026, 4, 1))
        self.assertIsNone(off["msp_floor_inr_qtl"])
        self.assertIsNone(off["price_to_msp_ratio"])
        self.assertIsNotNone(off["last_known_price"])
        # no ratio without a floor anywhere in the synthetic scope
        bad = self.conn.execute(
            """SELECT count(*) FROM features.price_features
               WHERE commodity_id = (SELECT commodity_id FROM public.commodity_master
                                     WHERE commodity_norm = 'zztestcrop')
                 AND price_to_msp_ratio IS NOT NULL AND msp_floor_inr_qtl IS NULL"""
        ).fetchone()[0]
        self.assertEqual(bad, 0)

    # --------------------------------------- weather / futures / leakage gate
    def test_32_weather_features_and_anomalies(self):
        # district row wins (M1 = district D1): latest obs <= T-1 is Jan 6
        r = self._row(M1, _d(2026, 1, 8))
        self.assertAlmostEqual(float(r["rain_7d_mm"]), 15.0, places=6)
        self.assertAlmostEqual(float(r["rain_30d_mm"]), 15.0, places=6)
        self.assertAlmostEqual(float(r["tmax_c"]), 40.0, places=6)
        self.assertAlmostEqual(float(r["tmin_c"]), 30.0, places=6)
        self.assertAlmostEqual(float(r["rain_cum_year_mm"]), 15.0, places=6)
        # off-monsoon January still sees monsoon-year 2025's cumulative (60)
        # carried forward by the view, but no prior-year Jan 6 row exists
        # for the same month-day -> rain anomaly NULL
        self.assertAlmostEqual(float(r["rain_cum_monsoon_mm"]), 60.0, places=6)
        self.assertIsNone(r["rain_cum_anomaly_pct"])
        # temp anomaly needs a prior-year window; none exists before 2025
        self.assertIsNone(r["temp_cum_anomaly_c"])
        # dormant weather families stay NULL (no agreed source/threshold)
        for col in ("rh_mean_pct", "rain_growing_mm", "rain_harvest_mm",
                    "extreme_rain_flag", "extreme_heat_flag"):
            self.assertIsNone(r[col], col)
        # state fallback (M3 = district D2, no district rows): latest obs
        # <= Feb 21 is the state series' Feb 10 row
        s = self._row(M3, _d(2026, 2, 22))
        self.assertIsNone(s["rain_7d_mm"])  # no obs in [Feb 15, Feb 21]
        self.assertAlmostEqual(float(s["rain_30d_mm"]), 20.0, places=6)
        self.assertAlmostEqual(float(s["tmax_c"]), 25.0, places=6)
        self.assertAlmostEqual(float(s["tmin_c"]), 15.0, places=6)
        self.assertAlmostEqual(float(s["rain_cum_year_mm"]), 30.0, places=6)
        self.assertIsNone(s["rain_cum_anomaly_pct"])
        self.assertIsNone(s["temp_cum_anomaly_c"])
        # monsoon season anomaly at M1 Jul 1: latest district obs Jun 30 2026
        j = self._row(M1, _d(2026, 7, 1))
        self.assertAlmostEqual(float(j["rain_7d_mm"]), 28.0, places=6)
        self.assertAlmostEqual(float(j["rain_30d_mm"]), 120.0, places=6)
        self.assertAlmostEqual(float(j["tmax_c"]), 38.0, places=6)
        self.assertAlmostEqual(float(j["rain_cum_year_mm"]), 135.0, places=6)
        self.assertAlmostEqual(float(j["rain_cum_monsoon_mm"]), 120.0, places=6)
        # prior year same month-day cum = 60 -> (120/60 - 1) * 100
        self.assertAlmostEqual(float(j["rain_cum_anomaly_pct"]), 100.0, places=6)
        # season-to-date mean tmax (Jun 2026 = 38) vs prior-year mean (32)
        self.assertAlmostEqual(float(j["temp_cum_anomaly_c"]), 6.0, places=6)

    def test_33_futures_features_mapped(self):
        # M1 Jan 1/3: no trade on or before the T-1 cutoff yet
        for day in (1, 3):
            r0 = self._row(M1, _d(2026, 1, day))
            self.assertFalse(r0["futures_present"])
            for col in ("futures_last_price", "futures_days_to_expiry",
                        "futures_basis_pct", "futures_curve_slope_pct"):
                self.assertIsNone(r0[col], col)
        # M1 Jan 7: cutoff Jan 6 -> the Jan 6 trade (two contracts)
        r = self._row(M1, _d(2026, 1, 7))
        self.assertTrue(r["futures_present"])
        self.assertAlmostEqual(float(r["futures_last_price"]), 110.0, places=6)
        self.assertEqual(r["futures_days_to_expiry"], 30)  # Feb 5 - Jan 6
        self.assertAlmostEqual(float(r["futures_curve_slope_pct"]), 10.0, places=6)
        self.assertAlmostEqual(float(r["futures_basis_pct"]),
                               (110.0 / 102.0 - 1) * 100, places=6)
        # M1 Jan 8: cutoff Jan 7 -> still the Jan 6 trade; last known Jan 7
        r8 = self._row(M1, _d(2026, 1, 8))
        self.assertAlmostEqual(float(r8["futures_last_price"]), 110.0, places=6)
        self.assertAlmostEqual(float(r8["futures_basis_pct"]),
                               (110.0 / 106.0 - 1) * 100, places=6)
        # M1 Feb 20: cutoff Feb 19 -> the Jan 11 single-contract trade
        r20 = self._row(M1, _d(2026, 2, 20))
        self.assertTrue(r20["futures_present"])
        self.assertAlmostEqual(float(r20["futures_last_price"]), 115.0, places=6)
        self.assertEqual(r20["futures_days_to_expiry"], 40)  # Feb 20 - Jan 11
        self.assertIsNone(r20["futures_curve_slope_pct"])
        self.assertAlmostEqual(float(r20["futures_basis_pct"]),
                               (115.0 / 109.0 - 1) * 100, places=6)
        # a trade dated on the origin day is never read (strict T-1)
        c = self.conn
        c.execute(
            """INSERT INTO features.futures_daily
                 (commodity, trade_date, contract_expiry, price,
                  days_to_expiry, source)
               VALUES (%s, %s, %s, 777, 52, %s)
               ON CONFLICT (commodity, trade_date, contract_expiry)
               DO UPDATE SET price = EXCLUDED.price""",
            (FUT_SYMBOL, _d(2026, 1, 8), _d(2026, 3, 1), WEATHER_SOURCE))
        try:
            self._rebuild()
            same_day = self._row(M1, _d(2026, 1, 8))
            self.assertAlmostEqual(float(same_day["futures_last_price"]),
                                   110.0, places=6)
            next_day = self._row(M1, _d(2026, 1, 9))
            self.assertAlmostEqual(float(next_day["futures_last_price"]),
                                   777.0, places=6)
        finally:
            c.execute("""DELETE FROM features.futures_daily
                         WHERE commodity=%s AND trade_date=%s""",
                      (FUT_SYMBOL, _d(2026, 1, 8)))
            self._rebuild()

    def test_34_futures_unmapped_no_substitute(self):
        c = self.conn
        c.execute("DELETE FROM features.futures_commodity_map WHERE market_symbol=%s",
                  (FUT_SYMBOL,))
        try:
            self._rebuild()
            rows = self._feature_rows()
            self.assertTrue(rows)
            for r in rows:
                self.assertFalse(r["futures_present"], r["price_date"])
                for col in ("futures_last_price", "futures_days_to_expiry",
                            "futures_basis_pct", "futures_curve_slope_pct"):
                    self.assertIsNone(r[col], col)
        finally:
            _insert_weather_futures(c)
            self._rebuild()

    def test_35_weather_leak_plant_at_origin_ignored(self):
        c = self.conn
        before = self._feature_rows(max_date=T_CUT)
        before_origin = {k: v for k, v in self._row(M2, T_CUT).items()
                         if k != "generated_at"}
        c.execute(
            """INSERT INTO features.weather_daily
                 (region_type, region_name, obs_date, rainfall_mm,
                  temp_max_c, temp_min_c, source)
               VALUES ('district', %s, %s, 999.0, 99.0, 88.0, %s)
               ON CONFLICT (region_type, region_name, obs_date) DO UPDATE
               SET rainfall_mm = EXCLUDED.rainfall_mm,
                   temp_max_c = EXCLUDED.temp_max_c,
                   temp_min_c = EXCLUDED.temp_min_c""",
            (D1, T_CUT, WEATHER_SOURCE))
        try:
            self._rebuild()
            # rows before the cut are unchanged and no column reads the plant
            self.assertEqual(before, self._feature_rows(max_date=T_CUT))
            after_origin = {k: v for k, v in self._row(M2, T_CUT).items()
                            if k != "generated_at"}
            self.assertEqual(before_origin, after_origin)
        finally:
            c.execute("""DELETE FROM features.weather_daily
                         WHERE region_type='district' AND region_name=%s
                           AND obs_date=%s""", (D1, T_CUT))
            self._rebuild()

    def test_36_leakage_fails_when_weather_reads_after_origin(self):
        c = self.conn
        c.execute(
            """INSERT INTO features.weather_daily
                 (region_type, region_name, obs_date, rainfall_mm,
                  temp_max_c, temp_min_c, source)
               VALUES ('district', %s, %s, 999.0, 99.0, 88.0, %s)
               ON CONFLICT (region_type, region_name, obs_date) DO UPDATE
               SET rainfall_mm = EXCLUDED.rainfall_mm,
                   temp_max_c = EXCLUDED.temp_max_c,
                   temp_min_c = EXCLUDED.temp_min_c""",
            (D1, T_CUT, WEATHER_SOURCE))
        old_lag = fbuild.SOURCE_LAG
        fbuild.SOURCE_LAG = 0  # simulated fault: the join reads obs <= T
        try:
            with self.assertRaises(gate.LeakageError) as ctx:
                fbuild.build(c, commodities=[COMMODITY], states=[STATE],
                             log=lambda m: None)
            exc = ctx.exception
            self.assertIn("rain_7d_mm", exc.feature)
            self.assertEqual(exc.origin, T_CUT)
            self.assertEqual(exc.source_date, T_CUT)
            self.assertIn(T_CUT.isoformat(), str(exc))
            self.assertIn(exc.feature, str(exc))
            # the failed chunk rolled back: the origin row keeps its
            # clean-build values (no leaky feature rows land)
            kept = {k: v for k, v in self._row(M2, T_CUT).items()
                    if k != "generated_at"}
            self.assertAlmostEqual(float(kept["tmax_c"]), 40.0, places=6)
        finally:
            fbuild.SOURCE_LAG = old_lag
            c.execute("""DELETE FROM features.weather_daily
                         WHERE region_type='district' AND region_name=%s
                           AND obs_date=%s""", (D1, T_CUT))
            self._rebuild()
        # after the plant is removed a clean build passes the gate
        clean = self._row(M2, T_CUT)
        self.assertAlmostEqual(float(clean["tmax_c"]), 40.0, places=6)

    def test_37_leakage_gate_clean_report(self):
        summary = self._rebuild()
        expected = {"weather", "futures", "price_history", "state", "arrivals",
                    "gap_age", "msp", "calendar", "crop_season", "festival",
                    "location"}
        self.assertEqual(set(summary["leakage_gate_blocks"]), expected)
        params = self.conn.execute(
            """SELECT params->'leakage_gate' FROM features.feature_runs
               WHERE run_id = %s""", (summary["run_id"],)).fetchone()[0]
        self.assertEqual(params["violations"], 0)
        blocks = params["blocks"]
        self.assertEqual(set(blocks), expected)
        for name, blk in blocks.items():
            self.assertTrue(blk["features"], name)
        self.assertGreater(blocks["weather"]["origins_checked"], 0)
        self.assertEqual(blocks["weather"]["max_source_date"], "2026-06-30")
        self.assertGreater(blocks["futures"]["origins_checked"], 0)
        self.assertEqual(blocks["futures"]["max_source_date"], "2026-01-11")
        for seeded in ("calendar", "crop_season", "festival", "location"):
            self.assertTrue(blocks[seeded].get("seeded"), seeded)

    def test_38_leakage_gate_unit_planted_provenance(self):
        c = self.conn
        cid = c.execute("SELECT commodity_id FROM public.commodity_master "
                        "WHERE commodity_norm = 'zztestcrop'").fetchone()[0]
        sid = c.execute("SELECT state_id FROM public.state_master "
                        "WHERE state_norm LIKE 'zzteststate%'").fetchone()[0]
        self._rebuild()  # leaves the chunk temp tables on this connection
        origin, source = T_CUT, T_CUT + dt.timedelta(days=1)
        c.execute("INSERT INTO chunk_prov (block, origin, max_source) "
                  "VALUES ('weather', %s, %s)", (origin, source))
        try:
            with self.assertRaises(gate.LeakageError) as ctx:
                gate.run_leakage_gate(c, {"commodity_id": cid, "state_id": sid})
            msg = str(ctx.exception)
            self.assertIn("rain_7d_mm", msg)
            self.assertIn("2026-02-15", msg)
            self.assertIn("2026-02-16", msg)
        finally:
            c.execute("DELETE FROM chunk_prov WHERE origin = %s", (origin,))
        clean = gate.run_leakage_gate(c, {"commodity_id": cid, "state_id": sid})
        self.assertEqual(clean["violations"], 0)
        self.assertIn("weather", clean["blocks"])
        self.assertIn("futures", clean["blocks"])


class RealDataPipelineTest(unittest.TestCase):
    """Real-data pipeline checks (Ragi/Tomato x Karnataka) on the live DB.

    Skipped cleanly when the dev DB is absent; these exercise the exact
    request examples end to end through the Phase 1 foundation.
    """

    @classmethod
    def setUpClass(cls):
        try:
            from app.db import connect

            cls.conn = connect()
        except Exception as e:  # pragma: no cover - dev DB absent
            raise unittest.SkipTest(f"dev DB unreachable: {e}")
        cls.ragi = cls.conn.execute(
            "SELECT commodity_id FROM public.commodity_master "
            "WHERE commodity_norm = 'ragi(finger millet)'").fetchone()
        cls.tomato = cls.conn.execute(
            "SELECT commodity_id FROM public.commodity_master "
            "WHERE commodity_norm = 'tomato'").fetchone()
        cls.ka = cls.conn.execute(
            "SELECT state_id FROM public.state_master "
            "WHERE state_norm = 'karnataka'").fetchone()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_01_ragi_karnataka(self):
        if not (self.ragi and self.ka):
            self.fail("ragi/karnataka missing from Phase 1 masters")
        cid, sid = self.ragi[0], self.ka[0]
        # Ragi (Finger Millet) and its spellings collapse to ONE canonical id
        self.assertEqual(
            self.conn.execute(
                """SELECT count(*) FROM public.commodity_alias
                   WHERE raw_name ILIKE '%%' || %s || '%%'
                     AND commodity_id <> %s""", ("ragi", cid,)).fetchone()[0], 0)
        built = fbuild.build(self.conn, commodities=[cid], states=[sid],
                             log=lambda m: None)
        self.assertGreater(built["rows_written"], 0)
        # every observed aggregate (mandi, date) pair gets exactly one
        # feature row — no invented rows, none dropped
        n_pairs = self.conn.execute(
            """SELECT count(*) FROM (
                 SELECT DISTINCT mandi_id, price_date
                 FROM public.daily_mandi_price_aggregates
                 WHERE commodity_id=%s AND state_id=%s) t""",
            (cid, sid)).fetchone()[0]
        n = self.conn.execute(
            """SELECT count(*) FROM features.price_features
               WHERE commodity_id=%s AND state_id=%s AND feature_version=%s""",
            (cid, sid, spec.FEATURE_VERSION)).fetchone()[0]
        self.assertEqual(n, n_pairs)
        self.assertGreater(n, 0)
        # spot check: the best-observed row's trailing 7d mean must equal
        # the same mandi's own aggregate mean over [T-7d, T-1]
        row = self.conn.execute(
            """SELECT f.roll_mean_7d, f.obs_count_7d, f.price_date, f.mandi_id
               FROM features.price_features f
               WHERE f.commodity_id=%s AND f.state_id=%s
               ORDER BY f.obs_count_7d DESC, f.price_date DESC LIMIT 1""",
            (cid, sid)).fetchone()
        expected = self.conn.execute(
            """SELECT avg(modal_price), count(*) FROM (
                 SELECT modal_price FROM public.daily_mandi_price_aggregates
                 WHERE commodity_id=%s AND state_id=%s AND mandi_id=%s
                   AND price_date >= %s - INTERVAL '7 days' AND price_date < %s
                 ORDER BY price_date DESC LIMIT 7) t""",
            (cid, sid, row[3], row[2], row[2])).fetchone()
        self.assertEqual(row[1], expected[1])
        self.assertAlmostEqual(float(row[0]), float(expected[0]), places=6)
        # Phase 3: sparse series expose density/staleness explicitly, and the
        # state-pooled context covers the days this mandi did not report.
        n_density, n_stale, n_state, n_cal = self.conn.execute(
            """SELECT count(*) FILTER (WHERE obs_density_30d IS NOT NULL),
                      count(*) FILTER (WHERE obs_density_30d IS NOT NULL
                                        AND days_since_last_obs >= 7),
                      count(*) FILTER (WHERE state_ret_7d IS NOT NULL),
                      count(*) FILTER (WHERE crop_calendar_known)
               FROM features.price_features
               WHERE commodity_id=%s AND state_id=%s""", (cid, sid)).fetchone()
        self.assertGreater(n_density, 0)
        self.assertGreater(n_stale, 0)   # sparse: gaps of a week or more
        self.assertGreater(n_state, 0)   # state context fills the gaps
        self.assertGreater(n_cal, 0)     # seeded calendar applies to Ragi
        bad = self.conn.execute(
            """SELECT count(*) FROM features.price_features
               WHERE commodity_id=%s AND state_id=%s
                 AND (obs_density_30d < 0 OR obs_density_30d > 1)""",
            (cid, sid)).fetchone()[0]
        self.assertEqual(bad, 0)

    def test_02_tomato_karnataka(self):
        if not (self.tomato and self.ka):
            self.fail("tomato/karnataka missing from Phase 1 masters")
        cid, sid = self.tomato[0], self.ka[0]
        built = fbuild.build(self.conn, commodities=[cid], states=[sid],
                             log=lambda m: None)
        self.assertGreater(built["rows_written"], 0)
        n_pairs = self.conn.execute(
            """SELECT count(*) FROM (
                 SELECT DISTINCT mandi_id, price_date
                 FROM public.daily_mandi_price_aggregates
                 WHERE commodity_id=%s AND state_id=%s) t""",
            (cid, sid)).fetchone()[0]
        n = self.conn.execute(
            """SELECT count(*) FROM features.price_features
               WHERE commodity_id=%s AND state_id=%s AND feature_version=%s""",
            (cid, sid, spec.FEATURE_VERSION)).fetchone()[0]
        self.assertEqual(n, n_pairs)
        # Karnataka tomato aggregates stop ~2026-04-18 (feed-side gap,
        # flagged in Phase 1): latest feature date must equal latest
        # aggregate date — no invented rows past the data
        latest = self.conn.execute(
            """SELECT max(price_date) FROM public.daily_mandi_price_aggregates
               WHERE commodity_id=%s AND state_id=%s""", (cid, sid)).fetchone()[0]
        f_latest = self.conn.execute(
            """SELECT max(price_date) FROM features.price_features
               WHERE commodity_id=%s AND state_id=%s""", (cid, sid)).fetchone()[0]
        self.assertEqual(f_latest, latest)

    def test_03_feature_version_tagged(self):
        n_null = self.conn.execute(
            "SELECT count(*) FROM features.price_features "
            "WHERE feature_version IS NULL").fetchone()[0]
        self.assertEqual(n_null, 0)
        n_v = self.conn.execute(
            "SELECT count(*) FROM features.price_features "
            "WHERE feature_version = %s", (spec.FEATURE_VERSION,)).fetchone()[0]
        self.assertGreater(n_v, 0)


if __name__ == "__main__":
    unittest.main()
