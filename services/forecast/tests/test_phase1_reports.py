"""Phase 1 coverage/consistency report tests.

Pure logic tests run offline; the report SQL is checked against the REAL dev
DB (DATABASE_URL, port 5433) with synthetic master rows (ZZRep* names) that
are removed again in tearDownClass — real data is never modified.
"""
import datetime as dt
import os
import unittest

import psycopg

from app.phase1.reports import (
    HEADERS,
    aggregate_coverage,
    coverage_by_state,
    format_table,
    name_consistency,
)

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgres://cropfresh:cropfresh-dev-only@127.0.0.1:5433/market_intel")

STATE, COMMODITY = "ZZRepState", "ZZRepCrop"


class ReportPureTests(unittest.TestCase):
    def test_empty_pairs_give_no_summary(self):
        self.assertIsNone(aggregate_coverage([]))

    def test_rollup_across_pairs(self):
        summary = aggregate_coverage([
            {"commodity": "A", "state": "S", "mandi": "M1", "mandi_id": 1,
             "is_active": True, "obs_days": 90, "expected_days": 100, "score": 80},
            {"commodity": "A", "state": "S", "mandi": "M2", "mandi_id": 2,
             "is_active": False, "obs_days": 50, "expected_days": 100, "score": 60},
        ])
        self.assertEqual(summary["mandis"], 2)
        self.assertEqual(summary["active_mandis"], 1)
        self.assertEqual(summary["obs_days"], 140)
        self.assertEqual(summary["expected_days"], 200)
        self.assertEqual(summary["missing_day_pct"], 30.0)
        self.assertEqual(summary["avg_score"], 70.0)

    def test_null_scores_and_zero_expected_days(self):
        summary = aggregate_coverage([
            {"commodity": "A", "state": "S", "mandi": "M1", "mandi_id": 1,
             "is_active": True, "obs_days": 0, "expected_days": 0, "score": None},
            {"commodity": "A", "state": "S", "mandi": "M2", "mandi_id": 2,
             "is_active": True, "obs_days": 0, "expected_days": 0, "score": None},
        ])
        self.assertIsNone(summary["missing_day_pct"])
        self.assertIsNone(summary["avg_score"])

    def test_format_table_shape(self):
        row = dict.fromkeys(HEADERS, "x")
        row.update({"commodity": "A", "latest_price_date": dt.date(2025, 1, 2)})
        lines = format_table([row]).splitlines()
        self.assertEqual(len(lines), 3)  # header, separator, one row
        self.assertEqual(lines[0], "| " + " | ".join(HEADERS) + " |")
        self.assertTrue(set(lines[1]) <= {"-", "|"})
        self.assertIn("| A |", lines[2])
        self.assertIn("| 2025-01-02 |", lines[2])


try:
    _DB = True
except Exception:  # pragma: no cover
    _DB = False


@unittest.skipUnless(_DB, "needs DATABASE_URL")
class ReportSqlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cls._cleanup(cur)
            cur.execute("INSERT INTO state_master (state_name, state_norm) "
                        "VALUES (%s, %s) RETURNING state_id",
                        (STATE, STATE.lower()))
            sid = cur.fetchone()[0]
            cur.execute("INSERT INTO district_master (state_id, district_name, "
                        "district_norm) VALUES (%s, %s, %s) RETURNING district_id",
                        (sid, "ZZRepDistrict", "zzrepdistrict"))
            did = cur.fetchone()[0]
            cur.execute("INSERT INTO commodity_master (commodity_name, commodity_norm) "
                        "VALUES (%s, %s) RETURNING commodity_id",
                        (COMMODITY, COMMODITY.lower()))
            cid = cur.fetchone()[0]
            cur.executemany("INSERT INTO commodity_alias (raw_name, commodity_id) "
                            "VALUES (%s, %s)",
                            [(COMMODITY, cid), (COMMODITY + " (Alt)", cid)])
            cur.execute("INSERT INTO mandi_master (state_id, district_id, mandi_name, "
                        "mandi_norm, is_active, geo_matched) "
                        "VALUES (%s, %s, 'ZZRepMandi', 'zzrepmandi', true, false) "
                        "RETURNING mandi_id", (sid, did))
            mid = cur.fetchone()[0]
            cur.execute("INSERT INTO commodity_mandi_data_quality (commodity_id, "
                        "mandi_id, state_id, first_date, last_date, total_observations, "
                        "obs_days, expected_days, missing_day_pct, data_quality_score) "
                        "VALUES (%s, %s, %s, %s, %s, 10, 9, 10, 10, 70)",
                        (cid, mid, sid, dt.date(2025, 1, 1), dt.date(2025, 1, 10)))

    @classmethod
    def tearDownClass(cls):
        with cls.conn.cursor() as cur:
            cls._cleanup(cur)
        cls.conn.close()

    @classmethod
    def _cleanup(cls, cur):
        cur.execute("DELETE FROM commodity_mandi_data_quality WHERE mandi_id IN "
                    "(SELECT mandi_id FROM mandi_master WHERE mandi_norm = 'zzrepmandi')")
        cur.execute("DELETE FROM mandi_master WHERE mandi_norm = 'zzrepmandi'")
        cur.execute("DELETE FROM commodity_master WHERE commodity_norm = %s",
                    (COMMODITY.lower(),))
        cur.execute("DELETE FROM state_master WHERE state_norm = %s", (STATE.lower(),))

    def test_coverage_by_state(self):
        rows = coverage_by_state(self.conn, [COMMODITY], state_name=STATE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["commodity"], COMMODITY)
        self.assertEqual(row["state"], STATE)
        self.assertEqual(row["mandis"], 1)
        self.assertEqual(row["active_mandis"], 1)
        self.assertEqual(row["observations"], 10)
        self.assertEqual(row["first_date"], dt.date(2025, 1, 1))
        self.assertEqual(row["last_date"], dt.date(2025, 1, 10))
        self.assertEqual(float(row["missing_day_pct"]), 10.0)
        self.assertEqual(float(row["dq_score"]), 70.0)
        self.assertEqual(row["latest_price_date"], dt.date(2025, 1, 10))

    def test_coverage_by_state_no_rows_for_unknown_state(self):
        self.assertEqual(coverage_by_state(self.conn, [COMMODITY],
                                           state_name="ZZNoSuchState"), [])

    def test_name_consistency_flags_variants_and_unmatched_mandis(self):
        variants, mandis_unmatched = name_consistency(self.conn)
        self.assertIn((COMMODITY, 2), variants)
        self.assertGreaterEqual(mandis_unmatched, 1)


if __name__ == "__main__":
    unittest.main()
