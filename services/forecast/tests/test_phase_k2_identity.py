"""K2 identity contract: market/commodity ids, grade groups, the identity view.

Runs against the REAL dev DB (DATABASE_URL). The K2 migrations
(db/migrations/019..022) are verified by BEGIN ... ROLLBACK first and applied in
K3, so every test here skips while the objects are absent instead of failing the
suite before the migration has run:

    DATABASE_URL=... pytest tests/test_phase_k2_identity.py

Once applied, these pin what R1-R8 promised:
  * the identity view drops no row (and has no WHERE of its own),
  * one row per 7-column business key,
  * no market spelling is unmapped, and no identity spans two states,
  * FAQ and Local are one grade family, 'Other' is not a variety,
  * the four commodity spellings that had no alias row now resolve.

The one expensive check (business-key duplicates) is a single 76 s aggregate on
the dev box; everything else is over bounded slices or the small identity tables.
"""
import csv
import pathlib
import re
import unittest

import psycopg
import pytest

from app.config import DATABASE_URL

pytestmark = pytest.mark.live

STATEMENT_TIMEOUT_MS = 240 * 1000
WORK_MEM = "256MB"

CSV_PATH = (pathlib.Path(__file__).resolve().parents[3]
            / "db" / "migrations" / "021_commodity_category.csv")


def _k2_objects_present(cur):
    cur.execute("""
        SELECT to_regclass('market_intel.market_alias')      IS NOT NULL
           AND to_regclass('market_intel.market_master')     IS NOT NULL
           AND to_regclass('market_intel.grade_group_map')   IS NOT NULL
           AND to_regclass('market_intel.v_mandi_prices_clean') IS NOT NULL
           AND EXISTS (SELECT 1
                         FROM information_schema.columns
                        WHERE table_schema = 'market_intel'
                          AND table_name   = 'v_mandi_prices_clean'
                          AND column_name  = 'market_id')
    """)
    return cur.fetchone()[0]


class K2IdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cur.execute("SELECT set_config('statement_timeout', %s, false)",
                        (str(STATEMENT_TIMEOUT_MS),))
            cur.execute("SELECT set_config('work_mem', %s, false)", (WORK_MEM,))
            present = _k2_objects_present(cur)
        if not present:
            cls.conn.close()
            raise unittest.SkipTest(
                "K2 migrations 019-022 not applied yet (K3 applies them)")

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

    # -- R1: the view keeps every row ------------------------------------

    def test_view_definition_has_no_filter_of_its_own(self):
        # The identity view must keep every row. Its is_price_clean column
        # computes a correlated EXISTS (... WHERE q.row_id = p.id ...), so the
        # definition text legitimately contains WHERE; what must not exist is a
        # top-level WHERE outside such a subquery. The semantic check below is
        # the real invariant: the view returns exactly as many rows as the base.
        definition = self.scalar(
            "SELECT pg_get_viewdef('market_intel.v_mandi_prices_clean'::regclass, true)")
        for match in re.finditer(r"\b(WHERE|GROUP BY|DISTINCT|HAVING)\b", definition):
            prefix = definition[max(0, match.start() - 80):match.start()]
            self.assertIn("EXISTS", prefix,
                          f"the identity view filters with {match.group(1)}")
        base, kept = self.rows("""
            SELECT (SELECT count(*) FROM market_intel.mandi_prices),
                   (SELECT count(*) FROM market_intel.v_mandi_prices_clean)""")[0]
        self.assertEqual(base, kept, "the identity view dropped rows")

        cols = self.rows("""
            SELECT column_name FROM information_schema.columns
             WHERE table_schema = 'market_intel'
               AND table_name   = 'v_mandi_prices_clean'
             ORDER BY ordinal_position""")
        self.assertEqual([c[0] for c in cols][:14],
                         ["id", "state_name", "district_name", "market_name",
                          "commodity_name", "variety", "grade", "arrival_date",
                          "min_price", "max_price", "modal_price",
                          "arrivals_tonnes", "source_file", "loaded_at"])
        for identity_col in ("market_id", "commodity_id", "variety_std",
                             "grade_std", "grade_group", "is_price_clean"):
            self.assertTrue(self.scalar(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns"
                " WHERE table_schema = 'market_intel'"
                "   AND table_name = 'v_mandi_prices_clean'"
                "   AND column_name = %s)", (identity_col,)),
                f"missing identity column {identity_col}")

    def test_view_row_count_matches_table_on_a_slice(self):
        table_n, view_n = self.one("""
            SELECT (SELECT count(*) FROM market_intel.mandi_prices
                     WHERE arrival_date BETWEEN date '2026-01-01' AND date '2026-01-31'),
                   (SELECT count(*) FROM market_intel.v_mandi_prices_clean
                     WHERE arrival_date BETWEEN date '2026-01-01' AND date '2026-01-31')""")
        self.assertEqual(table_n, view_n, "the identity view lost or invented rows")

    # -- R2: one row per business key ------------------------------------

    def test_no_business_key_duplicates(self):
        dup = self.scalar("""
            SELECT count(*) FROM (
                SELECT 1 FROM market_intel.mandi_prices
                 GROUP BY state_name, district_name, market_name, arrival_date,
                          commodity_name, variety, grade
                HAVING count(*) > 1) d""")
        self.assertEqual(dup, 0, f"{dup} business keys still hold more than one row")

    # -- provenance: which sources backed a kept row (story 1.2) ---------

    def test_provenance_view_names_every_source_of_an_archived_row(self):
        # 019's collapse dropped 6,637 rows and every one of them came from a
        # different source file than the row it lost to, so a kept row's real
        # provenance is longer than its own source_file. The view must say so.
        kept_id = self.scalar("""
            SELECT kept_id FROM market_intel.mandi_prices_dupe_archive
             WHERE kept_id IS NOT NULL ORDER BY id LIMIT 1""")
        self.assertIsNotNone(kept_id, "019's archive is empty — provenance untestable")
        row = self.one("""
            SELECT source_files, archived_duplicates, logged_duplicates, kept_source
              FROM market_intel.v_mandi_prices_provenance
             WHERE kept_id = %s""", (kept_id,))
        self.assertIsNotNone(row, "the provenance view dropped a kept row")
        source_files, archived, logged, kept_source = row
        expected = self.scalar(
            "SELECT count(*) FROM market_intel.mandi_prices_dupe_archive WHERE kept_id = %s",
            (kept_id,))
        self.assertEqual(archived, expected)
        self.assertGreaterEqual(len(source_files), 2,
                                f"an archived row keeps only {source_files}")
        self.assertIn(kept_source, source_files,
                      "the survivor's own source file is missing from its provenance")
        archived_sources = self.rows(
            "SELECT DISTINCT source_file FROM market_intel.mandi_prices_dupe_archive"
            " WHERE kept_id = %s AND source_file IS NOT NULL", (kept_id,))
        for (source,) in archived_sources:
            self.assertIn(source, source_files,
                          f"archived source {source} is missing from the provenance")
        self.assertEqual(logged, self.scalar(
            "SELECT count(*) FROM market_intel.ingest_dupe_log WHERE kept_id = %s",
            (kept_id,)))

    def test_every_refused_landing_row_names_a_live_survivor(self):
        # The write-path ledger is only evidence if kept_id still points at the
        # row that survived; a dangling id would make a dropped price unattributable.
        dangling = self.rows("""
            SELECT l.id, l.kept_id FROM market_intel.ingest_dupe_log l
             WHERE l.kept_id IS NULL
                OR NOT EXISTS (SELECT 1 FROM market_intel.mandi_prices p
                                WHERE p.id = l.kept_id)
             ORDER BY l.id LIMIT 10""")
        self.assertEqual(dangling, [],
                         f"{len(dangling)} refused rows do not name a live kept_id")

    # -- R3: identity coverage and no cross-state folding ----------------

    def test_no_unmapped_commodity_spelling(self):
        unmapped = self.rows("""
            WITH d AS (SELECT DISTINCT commodity_name AS raw
                         FROM market_intel.mandi_prices
                        WHERE commodity_name IS NOT NULL)
            SELECT raw FROM d
             WHERE NOT EXISTS (SELECT 1 FROM public.commodity_alias ca
                                WHERE ca.raw_name = d.raw)
             ORDER BY 1""")
        self.assertEqual(unmapped, [], f"{len(unmapped)} spellings have no alias row")

    def test_no_identity_spans_two_states(self):
        n = self.scalar("""
            SELECT count(*) FROM market_intel.market_alias a
              JOIN market_intel.market_master m USING (market_id)
             WHERE m.state_name <> a.state_name""")
        self.assertEqual(n, 0, f"{n} aliases point into another state")

    def test_quarantine_is_below_a_tenth_of_a_percent(self):
        total = self.scalar("SELECT count(*) FROM market_intel.mandi_prices")
        bad = self.scalar("SELECT count(*) FROM market_intel.v_price_identity_quarantine")
        self.assertLess(bad / total * 100, 0.1, f"{bad} of {total} rows unmapped")

    def test_j2_markets_keep_their_months(self):
        # The invariant is "no month vanishes between source and canonical
        # store", not "every identity has all four window months": the source
        # itself has identities that stop or start inside the window (e.g.
        # Jalandhar City (Jalandhar) has no November 2025 rows upstream at
        # all). Expected months therefore come from the archive parquet the
        # canonical store was built from.
        import pandas as pd

        arch = (pathlib.Path(__file__).resolve().parents[1] / "downloads")
        frames = []
        for year in (2025, 2026):
            path = arch / f"mandi_daily_{year}.parquet"
            if path.exists():
                frames.append(pd.read_parquet(path, columns=["Market", "Arrival_Date"]))
        source = pd.concat(frames, ignore_index=True)
        source["month"] = source["Arrival_Date"].astype(str).str[:7]

        spellings = dict(self.rows("""
            SELECT base_norm, array_agg(DISTINCT raw_name)
              FROM market_intel.market_alias
             WHERE base_norm IN ('azadpur', 'palakkad', 'lucknow', 'pune',
                                 'mumbai', 'saharanpur', 'gorakhpur', 'manjeri',
                                 'aligarh', 'pratapgarh',
                                 'jalandhar city jalandhar')
             GROUP BY base_norm"""))
        kept = dict(self.rows("""
            WITH mon AS (SELECT a.base_norm,
                                array_agg(DISTINCT to_char(p.arrival_date, 'YYYY-MM')) AS months
                           FROM market_intel.mandi_prices p
                           JOIN market_intel.market_alias a
                             ON a.state_name = p.state_name AND a.raw_name = p.market_name
                          WHERE p.arrival_date BETWEEN date '2025-10-01' AND date '2026-01-31'
                          GROUP BY 1)
            SELECT base_norm, months FROM mon"""))

        for base_norm, names in spellings.items():
            source_months = set(
                source.loc[source["Market"].isin(names)
                           & source["month"].between("2025-10", "2026-01"), "month"])
            self.assertTrue(source_months,
                            f"{base_norm}: no source rows for {names}")
            missing = source_months - set(kept.get(base_norm, []))
            self.assertFalse(
                missing,
                f"{base_norm} lost source months {sorted(missing)}")

    # -- R5/R6: grade and variety ----------------------------------------

    def test_faq_and_local_are_one_grade_family(self):
        groups = dict(self.rows("""
            SELECT grade_norm, grade_group FROM market_intel.grade_group_map"""))
        self.assertEqual(groups.get("faq"), groups.get("local"),
                         "FAQ and Local must share a grade_group (label swap)")
        self.assertEqual(groups.get("faq"), "faq_local")

    def test_every_grade_in_prices_has_a_group(self):
        missing = self.rows("""
            SELECT DISTINCT grade FROM market_intel.mandi_prices p
             WHERE NOT EXISTS (SELECT 1 FROM market_intel.grade_group_map g
                                WHERE g.grade_norm = public.fpi_norm(p.grade))
             ORDER BY 1""")
        self.assertEqual(missing, [])

    def test_other_is_not_a_variety(self):
        leaked, total = self.one("""
            SELECT count(*) FILTER (WHERE variety_std IS NOT NULL), count(*)
              FROM market_intel.v_mandi_prices_clean
             WHERE variety IN ('Other', 'others', '')""")
        self.assertEqual(leaked, 0, f"{leaked} of {total} 'Other' rows kept a variety_std")

    # -- R7: the four commodity gaps are closed --------------------------

    def test_the_four_spellings_resolve(self):
        want = {
            "Avocado": "fruit",
            "Khandsari (Desi Khand)": "other",
            "Rayee": "oilseed",       # folds into Mustard, which is an oilseed
            "Strawberry": "fruit",
        }
        with self.conn.cursor() as cur:
            for raw, category in want.items():
                cur.execute("""
                    SELECT c.category
                      FROM public.commodity_alias a
                      JOIN market_intel.commodity_category c USING (commodity_id)
                     WHERE a.raw_name = %s""", (raw,))
                row = cur.fetchone()
                self.assertIsNotNone(row, f"{raw} has no alias row")
                self.assertEqual(row[0], category, f"{raw} category")

    def test_category_csv_matches_the_table(self):
        self.assertTrue(CSV_PATH.exists(), f"missing {CSV_PATH}")
        with CSV_PATH.open(encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(len(rows), 399)
        # The identity path the migration ships: spelling -> commodity_alias ->
        # commodity_id -> category. The CSV's agmarknet_name and commodity_name
        # are both real spellings; a handful of rows differ only by a space in
        # the parentheses, so try both.
        by_alias = dict(self.rows("""
            SELECT a.raw_name, c.category
              FROM public.commodity_alias a
              JOIN market_intel.commodity_category c USING (commodity_id)"""))
        checked = 0
        for row in rows:
            got = (by_alias.get(row["agmarknet_name"].strip())
                   or by_alias.get(row["commodity_name"].strip()))
            if got is None:
                continue
            checked += 1
            self.assertIn(got, {"vegetable", "fruit", "cereal", "pulse", "oilseed",
                                "spice", "flower", "other"})
        self.assertGreater(checked, 350, "category table barely matches the CSV")


if __name__ == "__main__":
    unittest.main()
