"""Phase 2 invariant tests: name canonicalization, hygiene and gap ledger.

Runs against the REAL dev DB (DATABASE_URL, the pgdata/ cluster on 5433) and
pins the Phase 2 contract:

  * Ragi(Finger Millet) and every other spacing/case variant resolves to its
    commodity_master spelling through commodity_alias,
  * the write trigger canonicalizes commodity/state/district/mandi names and
    turns arrivals 0 into NULL, so a new variant cannot fragment a series,
  * a mandi is only linked to mandi_geo inside its own district, so Gazipur in
    Hapur and Gazipur in Ghazipur stay separate rows with separate coordinates,
  * unpopulated arrivals stay NULL (never 0) in the canonical store, and the
    commodity_mandi_data_quality mart covers every series, and
  * every calendar gap day carries the class its evidence supports: a curated
    source absence or a successful attempt is upstream_gap, no evidence at all
    is ingest_gap, and the ledger never invents either.

The write tests insert rows inside a transaction that is rolled back.
"""
import datetime as dt
import unittest

import psycopg

from app.config import DATABASE_URL
from app.phase2.gaps import classify

# Every read below finishes in seconds against the 28M-row store, so a hung
# statement should fail fast rather than hold the run for the old 20 minutes.
# work_mem lifts the gap-view hash aggregates off the 4MB default without
# letting them thrash the dev box.
STATEMENT_TIMEOUT_MS = 180 * 1000
WORK_MEM = "64MB"


class GapClassifierTests(unittest.TestCase):
    """Pure classification rules, no database."""

    def test_day_with_evidence_is_upstream(self):
        days = {dt.date(2026, 5, 1): ("upstream_gap", "feed_live:12_rows"),
                dt.date(2026, 5, 2): ("upstream_gap", "known_upstream:data.gov.in")}
        runs = classify(dt.date(2026, 5, 1), dt.date(2026, 5, 2), days)
        self.assertEqual(len(runs), 1)
        start, end, cls, covered, evidence = runs[0]
        self.assertEqual((start, end), (dt.date(2026, 5, 1), dt.date(2026, 5, 2)))
        self.assertEqual(cls, "upstream_gap")
        self.assertEqual(covered, 2)
        self.assertEqual(evidence, "feed_live:12_rows")

    def test_no_evidence_is_ingest(self):
        runs = classify(dt.date(2025, 11, 7), dt.date(2025, 11, 28), {})
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0][2], "ingest_gap")
        self.assertEqual(runs[0][3], 0)
        self.assertEqual(runs[0][4], None)

    def test_mixed_stretch_splits_at_the_boundary(self):
        days = {dt.date(2026, 4, 25): ("upstream_gap", "feed_run:x")}
        runs = classify(dt.date(2026, 4, 22), dt.date(2026, 4, 26), days)
        self.assertEqual([r[2] for r in runs],
                         ["ingest_gap", "upstream_gap", "ingest_gap"])
        self.assertEqual(runs[0][:2], (dt.date(2026, 4, 22), dt.date(2026, 4, 24)))
        self.assertEqual(runs[1][:2], (dt.date(2026, 4, 25), dt.date(2026, 4, 25)))
        self.assertEqual(runs[2][:2], (dt.date(2026, 4, 26), dt.date(2026, 4, 26)))

    def test_single_day_gap(self):
        runs = classify(dt.date(2026, 3, 7), dt.date(2026, 3, 7), {})
        self.assertEqual(runs, [(dt.date(2026, 3, 7), dt.date(2026, 3, 7),
                                 "ingest_gap", 0, None)])


class Phase2DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cur.execute("SET statement_timeout = '%s'" % STATEMENT_TIMEOUT_MS)
            cur.execute("SET work_mem = '%s'" % WORK_MEM)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def one(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()

    def scalar(self, sql, params=None):
        return self.one(sql, params)[0]

    def rows(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

    # -- commodity canonicalization ---------------------------------------

    def test_ragi_spacing_variant_resolves_to_canonical(self):
        self.assertEqual(
            self.scalar("SELECT public.fpi_canonical_commodity(%s)",
                        ("Ragi(Finger Millet)",)),
            "Ragi (Finger Millet)")
        self.assertEqual(
            self.scalar("""SELECT m.commodity_name
                             FROM public.commodity_alias ca
                             JOIN public.commodity_master m
                               ON m.commodity_id = ca.commodity_id
                            WHERE ca.raw_name = %s""",
                        ("Ragi(Finger Millet)",)),
            "Ragi (Finger Millet)")
        self.assertTrue(self.scalar(
            "SELECT EXISTS (SELECT 1 FROM public.commodity_master"
            " WHERE commodity_name = %s)", ("Ragi (Finger Millet)",)))
        self.assertEqual(self.scalar(
            "SELECT count(*) FROM market_intel.mandi_prices"
            " WHERE commodity_name = %s", ("Ragi(Finger Millet)",)), 0)
        self.assertGreater(self.scalar(
            "SELECT count(*) FROM market_intel.mandi_prices"
            " WHERE commodity_name = %s", ("Ragi (Finger Millet)",)), 0)

    def test_every_commodity_spelling_is_aliased(self):
        # ZZ% rows are synthetic debris left by tests/test_features.py, not
        # source spellings; they are reported separately, not aliased.
        unmapped = self.rows(
            """WITH d AS (
                   SELECT DISTINCT commodity_name AS raw
                     FROM market_intel.mandi_prices
                    WHERE commodity_name IS NOT NULL
                      AND commodity_name NOT LIKE 'ZZ%')
               SELECT raw FROM d
                WHERE NOT EXISTS (SELECT 1 FROM public.commodity_alias ca
                                   WHERE ca.raw_name = d.raw)
                ORDER BY 1""")
        self.assertEqual(unmapped, [], f"{len(unmapped)} commodity spellings have no alias row")

    def test_no_norm_group_carries_two_spellings(self):
        dupes = self.rows(
            """WITH spellings AS (
                   SELECT DISTINCT commodity_name
                     FROM market_intel.mandi_prices
                    WHERE commodity_name IS NOT NULL)
               SELECT public.fpi_norm(commodity_name) AS k,
                      count(DISTINCT commodity_name) AS spellings
                 FROM spellings
                GROUP BY 1 HAVING count(DISTINCT commodity_name) > 1""")
        self.assertEqual(dupes, [])

    # States that report prices but that mandi_geo has no district or mandi for:
    # there is no lat/lon to join, so their mandis stay unlinked. They are
    # reported by the link ledger, never dropped and never force-matched. A new
    # state in this gap is a missing-geodata finding, not a canonicalization
    # bug, so the test fails until this allowance is widened deliberately.
    STATES_WITHOUT_GEO = (
        "Andaman and Nicobar",
        "Arunachal Pradesh",
        "Chhattisgarh",
        "Delhi",
        "Jammu and Kashmir",
    )

    def test_state_spellings_resolve_and_join_mandi_geo(self):
        for variant, canonical in (("Uttrakhand", "Uttarakhand"),
                                   ("NCT of Delhi", "Delhi"),
                                   ("Chattisgarh", "Chhattisgarh"),
                                   ("Keralam", "Kerala")):
            self.assertEqual(
                self.scalar("SELECT public.fpi_canonical_state(%s)", (variant,)),
                canonical, variant)

        raw = [r[0] for r in self.rows(
            "SELECT DISTINCT state_name FROM market_intel.mandi_prices"
            " WHERE state_name IS NOT NULL")]
        canon = {s: self.scalar("SELECT public.fpi_canonical_state(%s)", (s,))
                 for s in raw}
        store = set(canon.values())
        geo = {r[0] for r in self.rows(
            "SELECT DISTINCT state FROM public.mandi_geo WHERE state IS NOT NULL")}

        # Stored states are already canonical: no raw spelling needs rewriting.
        self.assertEqual(sorted(s for s in raw if canon[s] != s), [],
                         "store states still carrying a non-canonical spelling")
        # The 5 geodata holes are exactly the documented ones; anything else is
        # an unexpected unmapped state and fails here.
        self.assertEqual(sorted(store - geo), sorted(self.STATES_WITHOUT_GEO),
                         "unexpected state spellings that do not join mandi_geo")
        # The allowance is a gap, not a blind spot: the rest must join.
        self.assertGreaterEqual(len(store & geo), 26,
                                "states that do join mandi_geo dropped below the "
                                "26 covered when Phase 2 was verified")

    # -- write-time enforcement -------------------------------------------

    def test_write_trigger_canonicalizes_and_nulls_zero_arrivals(self):
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO market_intel.mandi_prices
                           (state_name, district_name, market_name, commodity_name,
                            variety, grade, arrival_date, min_price, max_price,
                            modal_price, arrivals_tonnes, source_file)
                       VALUES ('Uttrakhand', 'Udhamsinghnagar',
                               'Bhagwanpur(Naveen Mandi Sthal) APMC',
                               'Ragi(Finger Millet)', 'Local', 'FAQ',
                               '2026-05-01', 1000, 1200, 1100, 0, %s)""",
                    ("test_phase2_canonicalization",))
                cur.execute(
                    """SELECT state_name, district_name, market_name,
                              commodity_name, arrivals_tonnes
                         FROM market_intel.mandi_prices
                        WHERE source_file = %s""",
                    ("test_phase2_canonicalization",))
                state, district, market, commodity, arrivals = cur.fetchone()
        self.assertEqual(state, "Uttarakhand")
        self.assertEqual(commodity, "Ragi (Finger Millet)")
        self.assertEqual(district, "UdhamSinghNagar")
        self.assertEqual(market, "Bhagwanpur (Naveen Mandi Sthal) APMC")
        self.assertIsNone(arrivals, "arrivals 0 must be stored as NULL")

    def test_unpopulated_arrivals_stay_null(self):
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO market_intel.mandi_prices
                           (state_name, district_name, market_name, commodity_name,
                            variety, grade, arrival_date, min_price, max_price,
                            modal_price, arrivals_tonnes, source_file)
                       VALUES ('Karnataka', 'Bengaluru Urban', 'ZZ P2 Market',
                               'Ragi (Finger Millet)', 'Local', 'FAQ',
                               '2026-05-02', 1000, 1200, 1100, NULL, %s)""",
                    ("test_phase2_canonicalization",))
                cur.execute(
                    "SELECT arrivals_tonnes FROM market_intel.mandi_prices"
                    " WHERE source_file = %s", ("test_phase2_canonicalization",))
                stored = cur.fetchone()[0]
        self.assertIsNone(stored)

    def test_arrivals_zero_never_persisted(self):
        self.assertEqual(self.scalar(
            "SELECT count(*) FROM market_intel.mandi_prices"
            " WHERE arrivals_tonnes = 0"), 0)

    # -- district-aware mandi disambiguation -------------------------------

    def test_same_named_mandi_stays_in_its_district(self):
        rows = self.rows(
            """SELECT district_name, geo_district, matched, match_method, row_count
                 FROM public.mandi_geo_link
                WHERE state_name = 'Uttar Pradesh'
                  AND market_name = 'Gazipur'
                  AND district_name IN ('Hapur', 'Ghazipur')
                ORDER BY district_name""")
        self.assertEqual([r[0] for r in rows], ["Ghazipur", "Hapur"])
        ghazipur, hapur = rows
        self.assertTrue(hapur[2], "Gazipur in Hapur must link to its own mandi")
        self.assertEqual(hapur[1], "Hapur")
        self.assertNotEqual(ghazipur[1], "Hapur",
                            "Ghazipur's Gazipur must not take Hapur's coordinates")
        self.assertFalse(ghazipur[2])
        self.assertEqual(ghazipur[3], "unmatched_geo_district")

    def test_no_matched_link_crosses_a_district(self):
        self.assertEqual(self.scalar(
            """SELECT count(*) FROM public.mandi_geo_link
                WHERE matched AND geo_district IS NOT NULL
                  AND public.fpi_norm(geo_district) <> public.fpi_norm(district_name)"""),
            0)

    def test_every_triple_is_accounted_for(self):
        triples, linked, bad = self.one(
            """SELECT count(*),
                      count(*) FILTER (WHERE matched),
                      count(*) FILTER (WHERE match_method IS NULL)
                 FROM public.mandi_geo_link""")
        self.assertGreater(triples, 0)
        self.assertEqual(bad, 0, "every triple must name a match method")
        self.assertGreater(linked, 0)

    # -- data quality mart -------------------------------------------------

    def test_quality_mart_covers_every_series(self):
        mart_series, mart_rows, bad_pct = self.one(
            """SELECT count(*), sum(row_count),
                      count(*) FILTER (WHERE missing_arrivals_pct NOT BETWEEN 0 AND 100
                                          OR outlier_pct NOT BETWEEN 0 AND 100)
                 FROM market_intel.commodity_mandi_data_quality""")
        store_series, store_rows = self.one(
            """SELECT count(*), sum(row_count) FROM (
                 SELECT count(*) AS row_count
                   FROM market_intel.mandi_prices
                  GROUP BY state_name, district_name, market_name, commodity_name) s""")
        self.assertEqual(mart_series, store_series)
        self.assertEqual(mart_rows, store_rows)
        self.assertEqual(bad_pct, 0)

    # -- gap ledger --------------------------------------------------------

    def test_named_windows_are_curated_upstream_gaps(self):
        windows = self.rows(
            "SELECT gap_start, gap_end FROM market_intel.known_upstream_gaps")
        self.assertIn((dt.date(2025, 11, 7), dt.date(2025, 11, 28)), windows)
        self.assertIn((dt.date(2026, 4, 22), dt.date(2026, 11, 25)), windows)

    def test_november_2025_days_are_upstream(self):
        classes = self.rows(
            """SELECT DISTINCT gap_class FROM market_intel.v_gap_day_class
                WHERE day BETWEEN DATE '2025-11-07' AND DATE '2025-11-28'""")
        self.assertEqual(classes, [("upstream_gap",)])

    def test_ingest_days_carry_no_request_evidence_and_no_rows(self):
        ingest = self.rows(
            """SELECT d.day, d.evidence,
                      (SELECT count(*) FROM market_intel.mandi_prices p
                        WHERE p.arrival_date = d.day)
                 FROM market_intel.v_gap_day_class d
                WHERE d.gap_class = 'ingest_gap'
                ORDER BY d.day""")
        self.assertTrue(ingest, "the classifier must be able to say ingest_gap")
        for day, evidence, observed_rows in ingest:
            self.assertEqual(evidence, "no_request_evidence", day)
            self.assertEqual(observed_rows, 0,
                             f"{day} has rows, so the feed was live")

    def test_ledger_agrees_with_the_day_class_view(self):
        mismatched = self.scalar(
            """SELECT count(*) FROM market_intel.calendar_gaps g
                 JOIN market_intel.v_gap_day_class d ON d.day = g.gap_start
                WHERE g.gap_class <> d.gap_class""")
        self.assertEqual(mismatched, 0)

    def test_upstream_has_evidence_and_ingest_does_not(self):
        self.assertEqual(self.scalar(
            """SELECT count(*) FROM market_intel.calendar_gaps
                WHERE (gap_class = 'upstream_gap') <> (feed_days_covered > 0)"""),
            0)

    def test_ledger_holds_both_classes(self):
        counts = dict(self.rows(
            "SELECT gap_class, count(*) FROM market_intel.calendar_gaps GROUP BY 1"))
        self.assertGreater(counts.get("upstream_gap", 0), 0)
        self.assertGreater(counts.get("ingest_gap", 0), 0)

    def test_gap_rows_are_internally_consistent(self):
        self.assertEqual(self.scalar(
            """SELECT count(*) FROM market_intel.calendar_gaps
                WHERE gap_end < gap_start
                   OR gap_days <> (gap_end - gap_start) + 1"""), 0)


if __name__ == "__main__":
    unittest.main()
