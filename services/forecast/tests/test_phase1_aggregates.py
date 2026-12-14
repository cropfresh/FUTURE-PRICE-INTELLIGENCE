"""Phase 1 daily-aggregate and master-build tests.

Runs the REAL masters/aggregates builders against the REAL dev DB
(DATABASE_URL, port 5433) inside a throwaway scope: every fixture row uses
the synthetic commodity 'ZZPhase1Crop' / state 'ZZPhase1State', inserted into
public.mandi_prices and removed again in tearDownClass. Real rows are only
read; the scoped builders touch synthetic ids only (mandi_master coordinate
enrichment is snapshotted and restored).
"""
import datetime as dt
import os
import unittest

import psycopg

from app.phase1 import build_aggregates, build_masters

import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgres://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel")

# Two raw spellings that must normalize to ONE canonical commodity. The
# builder strips surrounding whitespace on aliases (build_masters.py), so the
# alt spelling differs by CASE: same fpi_norm, distinct stripped alias.
COMMODITY = "ZZPhase1Crop"
COMMODITY_ALT = "ZZPhase1crop"
STATE = "ZZPhase1State"
DISTRICT = "ZZDistrict1"
M1, M2 = "ZZMandiA", "ZZMandiB"

D1, D2, D10 = dt.date(2025, 1, 1), dt.date(2025, 1, 2), dt.date(2025, 1, 10)

RAW_ROWS = [
    # commodity, mandi, state, district, variety, grade, date, min, max, modal
    (COMMODITY, M1, STATE, DISTRICT, "A", "FAQ", D1, 1000, 2000, 1500),
    (COMMODITY, M1, STATE, DISTRICT, "B", "FAQ", D1, 1100, 2100, 1700),  # 2nd variety
    (COMMODITY, M1, STATE, DISTRICT, "A", "FAQ", D2, 1010, 2010, 1510),
    (COMMODITY, M1, STATE, DISTRICT, "A", "FAQ", D10, 1050, 2050, 1550),  # 8-day gap
    (COMMODITY, M2, STATE, None, "A", "FAQ", D1, 900, 1900, 1400),        # no district
    (COMMODITY_ALT, M1, STATE, DISTRICT, "C", "FAQ", D1, 1200, 2200, 1750),  # alt spelling
]


class Phase1AggregateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cls._cleanup(cur)  # defensive: remove leftovers from a crashed run
            # Snapshot mandi_master enrichment columns the builders may touch.
            cur.execute("SELECT mandi_id, latitude, longitude, geo_matched, "
                        "is_active, data_quality_status FROM mandi_master")
            cls._mandi_snapshot = cur.fetchall()
            for r in RAW_ROWS:
                cur.execute(
                    "INSERT INTO mandi_prices (commodity, mandi, state, district, "
                    "variety, grade, arrival_date, min_price, max_price, modal_price, "
                    "source) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                    "'phase1-test-only')", r)
            build_masters.run(cls.conn, COMMODITY)
            build_masters.run(cls.conn, COMMODITY_ALT)
            # Final pass: display name = majority spelling, as a full rebuild does.
            build_masters.run(cls.conn, COMMODITY)
            cur.execute("SELECT commodity_id FROM commodity_alias WHERE raw_name = %s",
                        (COMMODITY,))
            cls.cid = cur.fetchone()[0]
            cur.execute("SELECT mandi_id FROM mandi_master mm JOIN state_master sm "
                        "ON sm.state_id = mm.state_id WHERE mm.mandi_norm = %s "
                        "AND sm.state_norm = %s", ("zzmandia", "zzphase1state"))
            cls.mid1 = cur.fetchone()[0]
            cur.execute("SELECT district_id FROM district_master WHERE district_norm = %s",
                        (DISTRICT.lower(),))
            cls.did = cur.fetchone()[0]
            # Pair DQ row the aggregates copy the score from.
            cur.execute(
                "INSERT INTO commodity_mandi_data_quality (commodity_id, mandi_id, "
                "state_id, first_date, last_date, total_observations, obs_days, "
                "expected_days, missing_day_pct, data_quality_score) "
                "VALUES (%s, %s, (SELECT state_id FROM state_master WHERE state_norm = %s), "
                "%s, %s, 4, 3, 10, 70, 77.5)",
                (cls.cid, cls.mid1, STATE.lower(), D1, D10))
            # Seed a known outlier day so the builder skips its own scan.
            cur.execute("CREATE TEMP TABLE IF NOT EXISTS t_outlier_days ("
                        "commodity_id integer, mandi_id integer, price_date date, "
                        "PRIMARY KEY (commodity_id, mandi_id, price_date))")
            cur.execute("TRUNCATE t_outlier_days")
            cur.execute("INSERT INTO t_outlier_days VALUES (%s, %s, %s)",
                        (cls.cid, cls.mid1, D1))
            build_aggregates.run(cls.conn, COMMODITY)

    @classmethod
    def tearDownClass(cls):
        with cls.conn.cursor() as cur:
            cur.execute("DELETE FROM daily_mandi_price_aggregates WHERE commodity_id = %s",
                        (cls.cid,))
            cls._cleanup(cur)
            cur.executemany(
                "UPDATE mandi_master SET latitude = %s, longitude = %s, "
                "geo_matched = %s, is_active = %s, data_quality_status = %s "
                "WHERE mandi_id = %s",
                [(lat, lon, geo, act, st, mid)
                 for mid, lat, lon, geo, act, st in cls._mandi_snapshot])
        cls.conn.close()

    @classmethod
    def _cleanup(cls, cur):
        cur.execute("DELETE FROM daily_mandi_price_aggregates WHERE commodity_id IN "
                    "(SELECT commodity_id FROM commodity_alias WHERE raw_name LIKE 'ZZPhase1%%')")
        cur.execute("DELETE FROM commodity_master WHERE commodity_norm LIKE 'zzphase1%%'")
        cur.execute("DELETE FROM state_master WHERE state_norm = %s", (STATE.lower(),))
        cur.execute("DELETE FROM mandi_prices WHERE commodity LIKE 'ZZPhase1%%' "
                    "OR state = %s", (STATE,))

    def _rows(self, columns, mandi_norm="zzmandia"):
        cols = ", ".join("a." + c.strip() for c in columns.split(","))
        with self.conn.cursor() as cur:
            cur.execute("SELECT " + cols + " FROM "
                        "daily_mandi_price_aggregates a JOIN mandi_master mm "
                        "ON mm.mandi_id = a.mandi_id WHERE commodity_id = %s "
                        "AND mm.mandi_norm = %s ORDER BY a.mandi_id, a.price_date",
                        (self.cid, mandi_norm))
            return cur.fetchall()

    def test_two_spellings_map_to_one_canonical_commodity(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT commodity_id, commodity_name FROM commodity_master "
                        "WHERE commodity_norm = %s", ("zzphase1crop",))
            row = cur.fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], self.cid)
            self.assertEqual(row[1], COMMODITY)  # majority spelling wins
            cur.execute("SELECT raw_name FROM commodity_alias WHERE commodity_id = %s "
                        "ORDER BY 1", (self.cid,))
            # Alias order is database-collation dependent (the two spellings
            # differ only by case); the contract is coverage, not ordering.
            self.assertCountEqual([r[0] for r in cur.fetchall()],
                                  [COMMODITY, COMMODITY_ALT])

    def test_one_row_per_pair_day(self):
        rows = self._rows("mandi_id, price_date")
        self.assertEqual(rows, [(self.mid1, D1), (self.mid1, D2), (self.mid1, D10)])
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM daily_mandi_price_aggregates "
                        "WHERE commodity_id = %s", (self.cid,))
            self.assertEqual(cur.fetchone()[0], 4)  # M2 adds one more day

    def test_day_aggregation_across_varieties(self):
        by_date = {r[0]: r[1:] for r in self._rows(
            "price_date, min_price, max_price, modal_price, observation_count, "
            "arrival_quantity")}
        mn, mx, modal, obs, arrivals = by_date[D1]
        self.assertEqual((float(mn), float(mx)), (1000.0, 2100.0))
        self.assertEqual(float(modal), 1600.0)  # median of 1500, 1700
        self.assertEqual(obs, 2)
        self.assertIsNone(arrivals)  # source feed carries no arrivals

    def test_dq_score_copied_and_outlier_flagged(self):
        by_date = {r[0]: r[1:] for r in self._rows(
            "price_date, data_quality_score, is_outlier")}
        score, outlier = by_date[D1]
        self.assertEqual(float(score), 77.5)
        self.assertTrue(outlier)

    def test_stale_flag_after_7_day_gap(self):
        flags = dict(self._rows("price_date, is_stale"))
        self.assertFalse(flags[D1])   # first day of the pair
        self.assertFalse(flags[D2])   # 1-day gap
        self.assertTrue(flags[D10])   # 8-day gap resumes the series

    def test_district_resolved_or_null(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT mm.mandi_norm, a.district_id FROM "
                        "daily_mandi_price_aggregates a JOIN mandi_master mm "
                        "ON mm.mandi_id = a.mandi_id WHERE commodity_id = %s",
                        (self.cid,))
            by_mandi = dict(cur.fetchall())
        self.assertEqual(by_mandi["zzmandia"], self.did)
        self.assertIsNone(by_mandi["zzmandib"])  # raw rows carry no district


if __name__ == "__main__":
    unittest.main()
