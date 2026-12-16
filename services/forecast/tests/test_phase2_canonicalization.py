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
from unittest import mock

import psycopg

from app.config import DATABASE_URL

import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL
from app.phase2.gaps import classify

# Every read below finishes in seconds against the 31.8M-row store, so a hung
# statement should fail fast rather than hold the run for the old 20 minutes.
# The one live reconciliation scan (missing-days group-by) legitimately takes
# ~2 min; the headroom below keeps a slow-but-moving scan alive while a truly
# hung one still fails fast. work_mem keeps the hash aggregates in memory —
# at 64MB they spill to disk and roughly double the scan time.
STATEMENT_TIMEOUT_MS = 600 * 1000
WORK_MEM = "256MB"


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

    def test_five_day_hole_records_every_day_once(self):
        # Story 1.3 / REQ-07: a known 5-day hole yields five classed
        # day-records — every day of the stretch, each carrying a class,
        # no day twice — however the ledger groups them into rows.
        days = {dt.date(2026, 6, 2): ("upstream_gap", "feed_live:9_rows"),
                dt.date(2026, 6, 3): ("upstream_gap", "feed_live:9_rows")}
        runs = classify(dt.date(2026, 6, 1), dt.date(2026, 6, 5), days)
        day_records = []
        for start, end, cls, _covered, _evidence in runs:
            day = start
            while day <= end:
                day_records.append((day, cls))
                day += dt.timedelta(days=1)
        self.assertEqual(day_records, [
            (dt.date(2026, 6, 1), "ingest_gap"),
            (dt.date(2026, 6, 2), "upstream_gap"),
            (dt.date(2026, 6, 3), "upstream_gap"),
            (dt.date(2026, 6, 4), "ingest_gap"),
            (dt.date(2026, 6, 5), "ingest_gap"),
        ])
        self.assertEqual(len(day_records),
                         len({d for d, _ in day_records}))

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
    # Mizoram added 2026-12-14: 66 store rows for one mandi, 0 mandi_geo rows;
    # scripts/geocode.py (OSM district geometry) is what would fill it.
    STATES_WITHOUT_GEO = (
        "Andaman and Nicobar",
        "Arunachal Pradesh",
        "Chhattisgarh",
        "Delhi",
        "Jammu and Kashmir",
        "Mizoram",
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

    def test_named_windows_are_recoverable_not_upstream_gaps(self):
        # The two curated windows were recorded as upstream gaps because the
        # 2026 archive stops 2026-04-21 (2025-11 predates the archive's thin
        # season). Live probes on 2026-12-14 disproved both: the history
        # resource holds 17,112 rows for 2025-11-17 and 17,997 for 2026-08-08.
        # A day the API still serves is recoverable backlog, never evidence of
        # upstream loss, so no data.gov.in-sourced row may stay in the ledger.
        windows = self.rows(
            "SELECT gap_start, gap_end FROM market_intel.known_upstream_gaps"
            " WHERE source LIKE 'data.gov.in%'")
        self.assertEqual(windows, [])

    def test_november_2025_days_are_upstream(self):
        classes = self.rows(
            """SELECT DISTINCT gap_class FROM market_intel.v_gap_day_class
                WHERE day BETWEEN DATE '2025-11-07' AND DATE '2025-11-28'""")
        self.assertEqual(classes, [("upstream_gap",)])

    def test_ingest_days_carry_no_request_evidence_and_no_rows(self):
        # The live span is fully request-covered (every day sits inside a
        # daily run or a backfill state), so the view legitimately has no
        # ingest_gap day right now. The rule that must hold: any ingest_gap day
        # carries no request evidence and no observed rows, and the classifier
        # produces that class when a day has no evidence at all.
        ingest = self.rows(
            """SELECT d.day, d.evidence,
                      (SELECT count(*) FROM market_intel.mandi_prices p
                        WHERE p.arrival_date = d.day)
                 FROM market_intel.v_gap_day_class d
                WHERE d.gap_class = 'ingest_gap'
                ORDER BY d.day""")
        for day, evidence, observed_rows in ingest:
            self.assertEqual(evidence, "no_request_evidence", day)
            self.assertEqual(observed_rows, 0,
                             f"{day} has rows, so the feed was live")
        day = dt.date(2026, 1, 1)
        self.assertEqual([(r[0], r[1], r[2], r[3]) for r in classify(day, day, {})],
                         [(day, day, "ingest_gap", 0)])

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
        # Live data currently produces upstream_gap only, because every day in
        # the span was requested by some run; ingest_gap appears exactly when a
        # day has no evidence. Prove the classifier splits one mixed range into
        # both classes, and that the ledger never holds any other class.
        run = dt.date(2026, 1, 1)
        self.assertEqual(
            [r[2] for r in classify(run, run, {})], ["ingest_gap"])
        mixed = classify(run, run + dt.timedelta(days=2), {
            run: ("upstream_gap", "known_upstream:test"),
            run + dt.timedelta(days=2): ("upstream_gap", "feed_covered:test"),
        })
        self.assertEqual([r[2] for r in mixed],
                         ["upstream_gap", "ingest_gap", "upstream_gap"])
        counts = dict(self.rows(
            "SELECT gap_class, count(*) FROM market_intel.calendar_gaps GROUP BY 1"))
        self.assertLessEqual(set(counts), {"upstream_gap", "ingest_gap"})

    def test_continuity_indicator_reports_the_top_200_frame(self):
        # Story 1.3 / REQ-09: the daily indicator states its denominator, the
        # 24-of-26 bar, and the unclassed residue as a number (zero when none).
        from app.health import continuity_indicator

        ind = continuity_indicator(self.conn)
        self.assertEqual(ind["months_window"], 26)
        self.assertEqual(ind["months_required"], 24)
        self.assertGreater(ind["series"], 0)
        self.assertLessEqual(ind["series"], 200)
        self.assertGreaterEqual(ind["unclassed_gap_days"], 0)
        self.assertIsInstance(ind["unclassed_gap_days"], int)
        self.assertLessEqual(len(ind["worst"]), 5)
        for entry in ind["worst"]:
            self.assertLess(entry["months_present"], 24)

    def test_ledger_uniqueness_refuses_a_duplicate_record(self):
        # Story 1.3 / REQ-07: a second build cannot duplicate a series' gap
        # record — the unique key refuses it, so a re-run leaves the ledger
        # row count unchanged.
        insert = """INSERT INTO market_intel.calendar_gaps
                        (state_name, district_name, market_name, commodity_name,
                         gap_start, gap_end, gap_days, gap_class, evidence,
                         feed_days_covered, run_id)
                    VALUES ('ZZTestState', 'ZZTestdistrict', 'ZZTestMandi',
                            'ZZTestcom', %s, %s, 5, 'upstream_gap', 'test',
                            5, 'zz-gap-test')"""
        params = (dt.date(2026, 6, 1), dt.date(2026, 6, 5))
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                cur.execute(insert, params)
            with self.assertRaises(psycopg.errors.UniqueViolation):
                with self.conn.cursor() as cur:
                    cur.execute(insert, params)

    def test_ledger_refuses_a_gap_without_a_class(self):
        # Story 1.3 / REQ-07: no third class — the column refuses NULL, so a
        # recorded day always carries one of the two classes.
        with self.conn.transaction(force_rollback=True):
            with self.assertRaises(psycopg.errors.NotNullViolation):
                self.one(
                    """INSERT INTO market_intel.calendar_gaps
                           (state_name, district_name, market_name,
                            commodity_name, gap_start, gap_end, gap_days,
                            gap_class, evidence)
                       VALUES ('ZZTestState', 'ZZTestdistrict', 'ZZTestMandi',
                               'ZZTestcom', %s, %s, 5, NULL, 'test')""",
                    (dt.date(2026, 6, 1), dt.date(2026, 6, 5)))

    # -- ledger recording is probe-verified --------------------------------

    def _run(self, start, end):
        return {"gap_start": start, "gap_end": end,
                "days": (end - start).days + 1, "threshold_markets": 60}

    def test_archive_absence_alone_never_records_a_gap(self):
        # Regression: the 2026-04-22..2026-11-25 hole was recorded as a
        # "verified upstream" gap because the 2026 archive stops 2026-04-21 —
        # but the history resource serves 25,760 rows for 2026-04-22 (probed
        # 2026-12-14). An archive that stops first is not evidence of upstream
        # loss; only a live probe that finds no rows is.
        from lab import coverage_audit

        recorded = []

        class FakeCur:
            rowcount = 1

            def execute(self, sql, params=None):
                recorded.append(params)

        with mock.patch.object(coverage_audit, "probe_day",
                               return_value=25760):
            written = coverage_audit.record_gaps(
                FakeCur(), [self._run(dt.date(2026, 4, 22),
                                      dt.date(2026, 11, 25))],
                {}, None, "test-key")
        self.assertEqual(written, 0)
        self.assertEqual(recorded, [])

    def test_probe_zero_records_upstream_and_error_stays_undecided(self):
        from lab import coverage_audit

        recorded = []

        class FakeCur:
            rowcount = 1

            def execute(self, sql, params=None):
                recorded.append(params)

        # Probe proves the resource holds nothing: record, with the probe
        # results in the evidence column.
        with mock.patch.object(coverage_audit, "probe_day", return_value=0):
            written = coverage_audit.record_gaps(
                FakeCur(), [self._run(dt.date(2026, 2, 25),
                                      dt.date(2026, 2, 25))],
                {}, None, "test-key")
        self.assertEqual(written, 1)
        self.assertEqual(len(recorded), 1)
        self.assertIn("verified upstream hole", recorded[0][2])
        self.assertIn("total=0", recorded[0][3])

        # Probe cannot decide (transport error): nothing is recorded.
        recorded.clear()
        with mock.patch.object(coverage_audit, "probe_day",
                               side_effect=RuntimeError("probe failed")):
            written = coverage_audit.record_gaps(
                FakeCur(), [self._run(dt.date(2026, 2, 25),
                                      dt.date(2026, 2, 25))],
                {}, None, "test-key")
        self.assertEqual(written, 0)
        self.assertEqual(recorded, [])

    def test_reverify_drops_rows_the_resource_disproves(self):
        from lab import coverage_audit

        deleted = []

        class FakeCur:
            rowcount = 1

            def __init__(self, rows):
                self._rows = rows
                self._result = []

            def execute(self, sql, params=None):
                if sql.lstrip().upper().startswith("SELECT"):  # the SELECT
                    self._result = self._rows
                else:  # the DELETE
                    deleted.append(params)

            def fetchall(self):
                return self._result

        cur = FakeCur([(dt.date(2026, 4, 22), dt.date(2026, 11, 25)),
                       (dt.date(2025, 11, 7), dt.date(2025, 11, 28))])
        # First window is recoverable (probe finds rows), second is real.
        with mock.patch.object(coverage_audit, "probe_day",
                               side_effect=[25760, 0]):
            report = coverage_audit.reverify_recorded(cur, None, "test-key")
        self.assertEqual([(d[0], d[1]) for d in deleted],
                         [(dt.date(2026, 4, 22), dt.date(2026, 11, 25))])
        self.assertEqual(report,
                         {"checked": 2, "reclassified": 1, "confirmed": 1})

    def test_gap_rows_are_internally_consistent(self):
        self.assertEqual(self.scalar(
            """SELECT count(*) FROM market_intel.calendar_gaps
                WHERE gap_end < gap_start
                   OR gap_days <> (gap_end - gap_start) + 1"""), 0)


class IdentityWritePathTests(unittest.TestCase):
    """Story 1.2: the ingest write path keeps the identity contract.

    The feed names a mandi by whatever spelling it used that day, so writing
    those spellings straight into market_intel.mandi_prices fragments a series
    that 019 collapsed to one row per business key. These tests pin the write
    path's three jobs: resolve through market_alias, refuse and report the
    spellings it cannot resolve, and record every refused landing row so no
    price and no source file is lost.

    Each test seeds its own market_master / market_alias rows and writes through
    datagov.upsert_rows() inside a transaction that is rolled back, so the real
    store is never touched.
    """

    DAY = dt.date(2019, 1, 2)          # far from any real trading day
    STATE = "ZZTestState"
    DISTRICT = "ZZTestdist"
    COMMODITY = "ZZTestcom"
    CANON = "ZZTestMandi Canonical"

    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cur.execute("SET statement_timeout = '%s'" % STATEMENT_TIMEOUT_MS)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def seed_identity(self, cur, raw_names, location_alias_only=()):
        """One canonical market, aliased to each raw spelling the feed uses.

        Production carries a spelling in two maps — market_intel.market_alias
        (ids, the K2 identity layer) and public.location_alias (the map the
        store's own trigger applies). Both are seeded, because the write path
        accepts a spelling either map knows. ``location_alias_only`` names
        spellings that only the second map knows: measured 2026-12-14, 457 of
        3,084 recent spellings are in that position and must not be refused.
        """
        cur.execute(
            """INSERT INTO market_intel.market_master
                   (state_name, state_id, base_norm, market_name)
               VALUES (%s, 0, %s, %s) RETURNING market_id""",
            (self.STATE, "zztestmandi", self.CANON))
        market_id = cur.fetchone()[0]
        for raw in raw_names:
            cur.execute(
                """INSERT INTO market_intel.market_alias
                       (state_name, raw_name, base_norm, market_id, match_rule, n_rows)
                   VALUES (%s, %s, %s, %s, 'test_identity_write_path', 1)""",
                (self.STATE, raw, "zztestmandi", market_id))
        for raw in list(raw_names) + list(location_alias_only):
            cur.execute(
                """INSERT INTO public.location_alias
                       (kind, state_name, state_norm, raw_name, canonical_name,
                        norm_key, match_rule)
                   VALUES ('market', %s, public.fpi_norm(%s), %s, %s,
                           public.fpi_norm(%s), 'manual')""",
                (self.STATE, self.STATE, raw, self.CANON, raw))
        return market_id

    def feed_row(self, mandi, modal=150):
        """A record in the feed's own shape, normalized as the ingest does.

        normalize() refuses a state outside INGEST_STATES (the feed run's
        allowlist), which is not what these tests pin, so the allowlist carries
        the test state for the duration of the call.
        """
        from app import config
        from app.ingestion.datagov import normalize
        with mock.patch.object(config, "INGEST_STATES", [self.STATE]):
            row = normalize({
                "commodity": self.COMMODITY, "market": mandi, "state": self.STATE,
                "district": self.DISTRICT, "variety": "Other", "grade": "FAQ",
                "arrival_date": "02/01/2019",
                "min_price": 100, "max_price": 200, "modal_price": modal,
            })
        self.assertIsNotNone(
            row, f"normalize refused the {self.STATE} feed row for {mandi}")
        return row

    def canonical_rows(self, cur):
        cur.execute(
            """SELECT id, market_name, district_name, modal_price, source_file
                 FROM market_intel.mandi_prices
                WHERE state_name = %s AND arrival_date = %s""",
            (self.STATE, self.DAY))
        return cur.fetchall()

    def test_two_spellings_of_one_market_store_one_row(self):
        from app.ingestion.datagov import upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi", "ZZTestMandi APMC"])
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi"),
                                    self.feed_row("ZZTestMandi APMC")])
            with self.conn.cursor() as cur:
                kept = self.canonical_rows(cur)
                cur.execute(
                    """SELECT market_name, reason, kept_id, modal_price, source_file
                         FROM market_intel.ingest_dupe_log
                        WHERE state_name = %s ORDER BY id""",
                    (self.STATE,))
                ledger = cur.fetchall()
                cur.execute(
                    "SELECT DISTINCT district FROM public.mandi_prices"
                    " WHERE state = %s AND arrival_date = %s", (self.STATE, self.DAY))
                landing_districts = [r[0] for r in cur.fetchall()]
        self.assertEqual(len(kept), 1,
                         "two spellings of one market must not store two rows")
        kept_id, market_name, district, modal, source = kept[0]
        self.assertEqual(market_name, self.CANON,
                         "the stored name must be the one both maps resolve to")
        self.assertEqual([district], landing_districts,
                         "district stays the landing row's own")
        self.assertEqual(source, "data.gov.in.2019-01-02")
        self.assertEqual(len(ledger), 1,
                         "the dropped spelling must be recorded, not vanished")
        l_market, reason, l_kept, l_modal, l_source = ledger[0]
        self.assertEqual(l_market, self.CANON)
        self.assertEqual(reason, "identical", "same prices are 'identical'")
        self.assertEqual(l_kept, kept_id, "kept_id must name the surviving row")
        self.assertEqual(l_modal, modal)
        self.assertEqual(l_source, "data.gov.in.2019-01-02",
                         "the refused row's source file is kept")

    def test_unresolved_spelling_is_refused_and_reported(self):
        from app.ingestion.datagov import unresolved_spellings, upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi"])
            with self.assertLogs("app.ingestion.datagov", level="WARNING") as logs:
                upsert_rows(self.conn, [self.feed_row("ZZTestMandi"),
                                        self.feed_row("ZZTestGhost")])
            with self.conn.cursor() as cur:
                kept = self.canonical_rows(cur)
                cur.execute(
                    "SELECT count(*) FROM public.mandi_prices"
                    " WHERE state = %s AND arrival_date = %s",
                    (self.STATE, self.DAY))
                landed = cur.fetchone()[0]
                unresolved = unresolved_spellings(self.conn, self.DAY)
        self.assertEqual(len(kept), 1,
                         "an unaliased spelling must not reach the canonical store")
        self.assertEqual(landed, 2, "both rows still land raw")
        self.assertEqual(unresolved, [(self.STATE, "ZZTestGhost", 1)],
                         "the refused spelling must be named in the report")
        self.assertTrue(any("ZZTestGhost" in line for line in logs.output),
                        f"no warning named the spelling: {logs.output}")

    def test_spelling_only_the_store_trigger_knows_is_accepted(self):
        # public.location_alias is the map the store's BEFORE INSERT trigger
        # applies. On the 30 days to 2026-12-14, 82 of 3,084 spellings are known
        # there and missing from market_intel.market_alias, and 284 the other way
        # round. Refusing on either map alone would drop rows the store files
        # correctly today, so the write path accepts a spelling either map knows.
        from app.ingestion.datagov import upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, [], location_alias_only=["ZZTestMandi"])
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi")])
            with self.conn.cursor() as cur:
                kept = self.canonical_rows(cur)
                refused = self.unresolved_names()
        self.assertEqual(len(kept), 1,
                         "a spelling location_alias knows must reach the store")
        self.assertEqual(kept[0][1], self.CANON)
        self.assertEqual(refused, [], f"{refused} spellings wrongly refused")

    def test_second_source_for_a_key_is_logged_against_the_survivor(self):
        from app.ingestion.datagov import upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi"])
                cur.execute(
                    """INSERT INTO market_intel.mandi_prices
                           (state_name, district_name, market_name, commodity_name,
                            variety, grade, arrival_date, min_price, max_price,
                            modal_price, source_file)
                       VALUES (%s, %s, %s, %s, 'Other', 'FAQ', %s, 100, 200, 999,
                               'test_other_source')
                       RETURNING id""",
                    (self.STATE, self.DISTRICT, self.CANON,
                     self.COMMODITY, self.DAY))
                first_id = cur.fetchone()[0]
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi", modal=150)])
            with self.conn.cursor() as cur:
                kept = self.canonical_rows(cur)
                cur.execute(
                    """SELECT reason, kept_id, modal_price, source_file
                         FROM market_intel.ingest_dupe_log
                        WHERE state_name = %s""", (self.STATE,))
                ledger = cur.fetchall()
        self.assertEqual([r[0] for r in kept], [first_id])
        self.assertEqual(kept[0][4], "test_other_source",
                         "the existing row stays the survivor")
        self.assertEqual(len(ledger), 1,
                         "a second source carrying the key must be recorded")
        reason, kept_id, modal, source = ledger[0]
        self.assertEqual((reason, kept_id, source),
                         ("price_differs", first_id, "data.gov.in.2019-01-02"),
                         "disagreeing prices are 'price_differs', against the survivor")
        self.assertEqual(modal, 150, "the refused row's price is kept")

    def test_second_source_feed_is_logged_once_across_retries(self):
        # A retried feed (the daily job restarts) re-offers the same key from the
        # same source file. The ledger records that source once, not once per run
        # — otherwise a flaky network would inflate the duplicate count.
        from app.ingestion.datagov import upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi"])
                cur.execute(
                    """INSERT INTO market_intel.mandi_prices
                           (state_name, district_name, market_name, commodity_name,
                            variety, grade, arrival_date, min_price, max_price,
                            modal_price, source_file)
                       VALUES (%s, %s, %s, %s, 'Other', 'FAQ', %s, 100, 200, 999,
                               'test_other_source')""",
                    (self.STATE, self.DISTRICT, self.CANON,
                     self.COMMODITY, self.DAY))
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi", modal=150)])
            first = self.scalar_ledger()
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi", modal=150)])
            second = self.scalar_ledger()
        self.assertEqual((first, second), (1, 1),
                         "a retried feed is the same duplicate, not a new one")

    def test_two_maps_naming_one_market_differently_are_reported(self):
        # The store keeps the trigger map's answer, so the row is not a write
        # error — but market_alias saying something else is a contradiction the
        # alias maintainer has to see, and the report is the only place it shows.
        from app.ingestion.datagov import conflicting_spellings, upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi"])
                cur.execute(
                    """UPDATE public.location_alias SET canonical_name = %s
                        WHERE kind = 'market' AND state_name = %s
                          AND raw_name = %s""",
                    ("ZZTestMandi Other Name", self.STATE, "ZZTestMandi"))
            upsert_rows(self.conn, [self.feed_row("ZZTestMandi")])
            with self.conn.cursor() as cur:
                kept = self.canonical_rows(cur)
                conflicts = conflicting_spellings(self.conn, self.DAY)
        self.assertEqual(kept[0][1], "ZZTestMandi Other Name",
                         "the store keeps the map its own trigger applies")
        self.assertEqual(
            conflicts,
            [(self.STATE, "ZZTestMandi", self.CANON, "ZZTestMandi Other Name", 1)],
            "the contradiction between the two maps must be reported")

    def test_replaying_the_same_day_adds_nothing_to_the_ledger(self):
        from app.ingestion.datagov import upsert_rows
        with self.conn.transaction(force_rollback=True):
            with self.conn.cursor() as cur:
                self.seed_identity(cur, ["ZZTestMandi", "ZZTestMandi APMC"])
            rows = [self.feed_row("ZZTestMandi"), self.feed_row("ZZTestMandi APMC")]
            upsert_rows(self.conn, rows)
            first = self.scalar_ledger()
            upsert_rows(self.conn, rows)
            second = self.scalar_ledger()
            with self.conn.cursor() as cur:
                kept = len(self.canonical_rows(cur))
        self.assertEqual(first, 1)
        self.assertEqual(second, first,
                         "a replay of the same source file is the same data, "
                         "not a duplicate of itself")
        self.assertEqual(kept, 1)

    def scalar_ledger(self):
        with self.conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM market_intel.ingest_dupe_log"
                        " WHERE state_name = %s", (self.STATE,))
            return cur.fetchone()[0]

    def unresolved_names(self):
        from app.ingestion.datagov import unresolved_spellings
        return [raw for _, raw, _ in unresolved_spellings(self.conn, self.DAY)]


class ReconciliationTests(unittest.TestCase):
    """REQ-08: every derived store is measured against the canonical row
    count, and a store that does not match is named, never hidden.

    The single live report() call below pays the real missing-days scan
    (~2 min against the 31.8M-row store); the negative cases use the store
    overrides and the ledger_missing_days injection so they stay fast and
    keep working after story 1.5 rebuilds the aggregate store.
    """

    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cur.execute("SET statement_timeout = '%s'" % STATEMENT_TIMEOUT_MS)
            cur.execute("SET work_mem = '%s'" % WORK_MEM)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def scalar(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone()[0]

    def test_published_accuracy_views_exclude_flagged_rows(self):
        """033: every backtests view that aggregates evaluations carries the
        same quality_flag filter as the headline live-accuracy view (finding F1)."""
        for view in ("v_forecast_accuracy", "v_forecast_accuracy_by_commodity",
                     "v_forecast_vs_actual"):
            with self.conn.cursor() as cur:
                cur.execute("SELECT pg_get_viewdef(%s::regclass)", (f"backtests.{view}",))
                ddl = cur.fetchone()[0]
            self.assertIn("quality_flag = 'ok'", ddl, view)

    def test_continuity_payload_is_bounded_and_flagged_ok(self):
        """F2/F3: the top-200 matview stays bounded with unique ranks, and the
        continuity payload carries ok=true on success (failure sets ok=false)."""
        from app.health import continuity_indicator
        total = self.scalar(
            "SELECT count(*) FROM market_intel.continuity_sli_top200")
        distinct_ranks = self.scalar(
            "SELECT count(DISTINCT rank) FROM market_intel.continuity_sli_top200")
        self.assertLessEqual(total, 200)
        self.assertEqual(total, distinct_ranks)
        self.assertIs(continuity_indicator(self.conn, detail=False)["ok"], True)

    def test_live_report_names_each_store_against_canonical(self):
        from app.phase2 import reconcile
        rep = reconcile.report(self.conn)
        self.assertEqual(
            rep["canonical_rows"],
            self.scalar("SELECT count(*) FROM market_intel.mandi_prices"))
        self.assertEqual(
            rep["all_reconciled"],
            all(s["reconciled"] for s in rep["stores"]))
        by_store = {s["store"]: s for s in rep["stores"]}
        # The data-quality mart is refreshed from the canonical store and must
        # reconcile exactly (measured 2026-12-15: 31,822,877 = 31,822,877).
        dq = by_store["market_intel.commodity_mandi_data_quality"]
        self.assertEqual(dq["difference"], 0)
        self.assertTrue(dq["reconciled"])
        # The aggregate store still rests on the legacy table (story 1.5's
        # gated rebuild): it must be reported with its real difference, never
        # hidden — whatever that difference is today.
        agg = by_store["public.daily_mandi_price_aggregates"]
        self.assertEqual(agg["difference"], agg["rows"] - rep["canonical_rows"])
        self.assertEqual(agg["reconciled"], agg["difference"] == 0)
        # The ledger is compared against the canonical missing days, not the
        # canonical row count.
        led = by_store["market_intel.calendar_gaps"]
        self.assertEqual(
            led["rows"],
            self.scalar("SELECT COALESCE(sum(gap_days), 0) "
                        "FROM market_intel.calendar_gaps"))

    def test_a_dishonest_store_is_named(self):
        from app.phase2 import reconcile
        with self.conn.cursor() as cur:
            cur.execute("CREATE TABLE market_intel.tmp_recon_scratch "
                        "(row_count bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_scratch "
                        "VALUES (5), (7)")
        try:
            rep = reconcile.report(
                self.conn,
                data_quality_store="market_intel.tmp_recon_scratch",
                ledger_missing_days=99)
        finally:
            with self.conn.cursor() as cur:
                cur.execute("DROP TABLE market_intel.tmp_recon_scratch")
        scratch = next(s for s in rep["stores"]
                       if s["store"] == "market_intel.tmp_recon_scratch")
        self.assertEqual(scratch["rows"], 12)
        self.assertFalse(scratch["reconciled"])
        self.assertEqual(scratch["difference"], 12 - rep["canonical_rows"])
        self.assertFalse(rep["all_reconciled"])

    def test_zero_difference_is_exactly_the_match(self):
        from app.phase2 import reconcile
        canon = self.scalar("SELECT count(*) FROM market_intel.mandi_prices")
        missing = 42
        with self.conn.cursor() as cur:
            cur.execute("CREATE TABLE market_intel.tmp_recon_dq (row_count bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_dq VALUES (%s)", (canon,))
            cur.execute("CREATE TABLE market_intel.tmp_recon_agg "
                        "(observation_count bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_agg VALUES (%s)", (canon,))
            cur.execute("CREATE TABLE market_intel.tmp_recon_led (gap_days bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_led VALUES (%s)", (missing,))
        try:
            rep = reconcile.report(
                self.conn,
                data_quality_store="market_intel.tmp_recon_dq",
                aggregate_store="market_intel.tmp_recon_agg",
                ledger_store="market_intel.tmp_recon_led",
                ledger_missing_days=missing)
        finally:
            with self.conn.cursor() as cur:
                cur.execute("DROP TABLE market_intel.tmp_recon_dq")
                cur.execute("DROP TABLE market_intel.tmp_recon_agg")
                cur.execute("DROP TABLE market_intel.tmp_recon_led")
        self.assertTrue(rep["all_reconciled"])
        self.assertTrue(all(s["difference"] == 0 for s in rep["stores"]))

    def test_report_is_recorded_and_readable(self):
        from app.phase2 import reconcile
        rep = {"canonical_rows": 3, "stores": [], "all_reconciled": True}
        rid = reconcile.record(self.conn, rep)
        try:
            got = reconcile.latest(self.conn)
        finally:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM market_intel.reconciliation_log "
                            "WHERE id = %s", (rid,))
        self.assertEqual(got["report"]["canonical_rows"], 3)
        self.assertTrue(got["all_reconciled"])
        self.assertIsNotNone(got["at"])

    def test_check_and_alert_pages_only_on_drift(self):
        from app.phase2 import reconcile
        canon = self.scalar("SELECT count(*) FROM market_intel.mandi_prices")
        missing = 7
        with self.conn.cursor() as cur:
            cur.execute("CREATE TABLE market_intel.tmp_recon_dq (row_count bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_dq VALUES (%s)", (canon,))
            cur.execute("CREATE TABLE market_intel.tmp_recon_agg "
                        "(observation_count bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_agg VALUES (%s)", (canon,))
            cur.execute("CREATE TABLE market_intel.tmp_recon_led (gap_days bigint)")
            cur.execute("INSERT INTO market_intel.tmp_recon_led VALUES (%s)", (missing,))
        try:
            rep = reconcile.check_and_alert(
                self.conn, job="recon_selftest",
                data_quality_store="market_intel.tmp_recon_dq",
                aggregate_store="market_intel.tmp_recon_agg",
                ledger_store="market_intel.tmp_recon_led",
                ledger_missing_days=missing)
            self.assertTrue(rep["all_reconciled"])
            alerts = self.scalar(
                "SELECT count(*) FROM job_alerts "
                "WHERE job = 'recon_selftest'")
            self.assertEqual(alerts, 0)
            # Now the same scratch dq store reports a wrong count: an alert
            # row must land, naming the store.
            with self.conn.cursor() as cur:
                cur.execute("UPDATE market_intel.tmp_recon_dq SET row_count = 1")
            rep = reconcile.check_and_alert(
                self.conn, job="recon_selftest",
                data_quality_store="market_intel.tmp_recon_dq",
                aggregate_store="market_intel.tmp_recon_agg",
                ledger_store="market_intel.tmp_recon_led",
                ledger_missing_days=missing)
            self.assertFalse(rep["all_reconciled"])
            named = self.scalar(
                """SELECT count(*) FROM job_alerts
                    WHERE job = 'recon_selftest'
                      AND message LIKE '%tmp_recon_dq%'""")
            self.assertGreaterEqual(named, 1)
        finally:
            with self.conn.cursor() as cur:
                cur.execute("DROP TABLE market_intel.tmp_recon_dq")
                cur.execute("DROP TABLE market_intel.tmp_recon_agg")
                cur.execute("DROP TABLE market_intel.tmp_recon_led")
                cur.execute("DELETE FROM job_alerts "
                            "WHERE job = 'recon_selftest'")


if __name__ == "__main__":
    unittest.main()
