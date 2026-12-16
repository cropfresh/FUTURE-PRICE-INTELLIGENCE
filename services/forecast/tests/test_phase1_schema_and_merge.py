"""Phase 1 invariant tests against the REAL dev DB (DATABASE_URL, port 5433).

Read-only: these tests never INSERT, UPDATE or DELETE anything. They pin the
Phase 1 contract from docs/market-intelligence/05-TICKET-FPI-001.md:

  * the canonical master / alias tables exist and are populated,
  * the features.* and backtests.* base tables exist,
  * every index on market_intel.mandi_prices is valid and ready,
  * market_intel.mandi_prices has no null keys and no non-positive modal_price,
  * no valid, resolvable row of public.mandi_prices is missing from the
    canonical store (compared in resolved space — the 018 write trigger
    canonicalizes state/district/market/commodity, so raw landing spellings
    are not what the store holds),
  * a (state, commodity, arrival_date) lookup is served by
    idx_mandi_prices_state_commodity_date, never by a full table scan.
"""
import unittest

import psycopg

from app.config import DATABASE_URL

import pytest

pytestmark = pytest.mark.live  # reads the real dev Postgres on DATABASE_URL

# Business key: the same mandi name can legitimately occur in several districts
# (e.g. Gazipur in both Hapur and Ghazipur), so the key includes state and
# district — matching uq_mandi_price_record and the anti-join in
# db/migrations/014_consolidate_public_prices.up.sql.
BUSINESS_KEY = ("state_name", "district_name", "market_name", "arrival_date",
                "commodity_name", "COALESCE(variety, '')", "COALESCE(grade, '')")

REQUIRED_TABLES = [
    ("public", "commodity_master"),
    ("public", "commodity_alias"),
    ("public", "state_master"),
    ("public", "district_master"),
    ("public", "mandi_master"),
    ("public", "mandi_geo"),
    ("market_intel", "mandi_prices"),
    ("public", "mandi_prices"),
    ("features", "price_features"),
    ("features", "crop_calendar"),
    ("features", "festival_calendar"),
    ("features", "mandi_neighbours"),
    ("features", "feature_runs"),
    ("backtests", "backtest_runs"),
    ("backtests", "baseline_metrics"),
    ("backtests", "baseline_predictions"),
]

REQUIRED_MASTER_COUNTS = [
    ("public", "commodity_master", 1),
    ("public", "commodity_alias", 1),
    ("public", "state_master", 1),
    ("public", "district_master", 1),
    ("public", "mandi_master", 1),
]

REQUIRED_INDEXES = [
    "idx_mandi_prices_state_commodity_date",
    "idx_mandi_prices_commodity_date",
]

# Long aggregate scans over 28M rows: keep a runaway query from hanging the
# suite forever.
STATEMENT_TIMEOUT_MS = 10 * 60 * 1000


class Phase1SchemaAndMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = psycopg.connect(DATABASE_URL, autocommit=True)
        with cls.conn.cursor() as cur:
            cur.execute("SET statement_timeout = '%s'"
                        % STATEMENT_TIMEOUT_MS)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def _scalar(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        return None if row is None else row[0]

    # ------------------------------------------------------------------
    # Schema objects
    # ------------------------------------------------------------------
    def test_required_tables_and_views_exist(self):
        placeholders = ", ".join(["(%s, %s)"] * len(REQUIRED_TABLES))
        params = [v for pair in REQUIRED_TABLES for v in pair]
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT n.nspname, c.relname FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE (n.nspname, c.relname) IN (" + placeholders + ") "
                "AND c.relkind IN ('r', 'v', 'm', 'p')",
                params)
            found = set(cur.fetchall())
        missing = [t for t in REQUIRED_TABLES if tuple(t) not in found]
        self.assertEqual(missing, [],
                         "missing Phase 1 schema objects: %s" % missing)

    def test_backtest_views_exist(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT viewname FROM pg_views WHERE schemaname = 'backtests'")
            views = {r[0] for r in cur.fetchall()}
        forecast_views = [v for v in views if v.startswith("v_forecast_")]
        self.assertTrue(forecast_views,
                        "no backtests.v_forecast_* views found: %s" % views)

    def test_master_tables_are_populated(self):
        for schema, table, minimum in REQUIRED_MASTER_COUNTS:
            n = self._scalar(
                'SELECT count(*) FROM "%s"."%s"' % (schema, table))
            self.assertIsNotNone(n)
            self.assertGreaterEqual(
                n, minimum,
                "%s.%s has %s rows, expected >= %s" % (schema, table, n, minimum))

    def test_mandi_prices_indexes_valid_and_ready(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT i.indexname, x.indisvalid, x.indisready "
                "FROM pg_indexes i "
                "JOIN pg_class c ON c.relname = i.indexname "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                " AND n.nspname = i.schemaname "
                "JOIN pg_index x ON x.indexrelid = c.oid "
                "WHERE i.schemaname = 'market_intel' "
                "AND i.tablename = 'mandi_prices'")
            rows = cur.fetchall()
        self.assertTrue(rows, "no indexes found on market_intel.mandi_prices")
        bad = [name for name, valid, ready in rows if not (valid and ready)]
        self.assertEqual(
            bad, [],
            "invalid or not-ready indexes on market_intel.mandi_prices: %s" % bad)
        names = {name for name, _, _ in rows}
        for required in REQUIRED_INDEXES:
            self.assertIn(required, names,
                          "required index %s missing" % required)

    # ------------------------------------------------------------------
    # Data hygiene on the canonical store
    # ------------------------------------------------------------------
    def test_no_null_keys_or_nonpositive_prices(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FILTER (WHERE arrival_date IS NULL), "
                "count(*) FILTER (WHERE commodity_name IS NULL), "
                "count(*) FILTER (WHERE market_name IS NULL), "
                "count(*) FILTER (WHERE modal_price IS NULL), "
                "count(*) FILTER (WHERE modal_price <= 0) "
                "FROM market_intel.mandi_prices")
            null_date, null_commodity, null_mandi, null_price, nonpos = cur.fetchone()
        self.assertEqual((null_date, null_commodity, null_mandi, null_price),
                         (0, 0, 0, 0),
                         "null keys in market_intel.mandi_prices")
        self.assertEqual(nonpos, 0,
                         "%s rows with null/non-positive modal_price" % nonpos)

    def test_no_duplicate_business_keys(self):
        key = ", ".join(BUSINESS_KEY)
        n = self._scalar(
            "SELECT count(*) FROM (SELECT 1 FROM market_intel.mandi_prices "
            "GROUP BY %s HAVING count(*) > 1) d" % key)
        self.assertEqual(
            n, 0,
            "%s duplicate business-key groups (state, district, mandi, "
            "arrival_date, commodity, variety, grade). Note that mandi names "
            "repeat across districts (e.g. Gazipur in both Hapur and "
            "Ghazipur); those are distinct records and are meant to stay."
            % n)

    # ------------------------------------------------------------------
    # Merge completeness: public -> market_intel
    # ------------------------------------------------------------------
    def test_no_unmigrated_valid_public_rows(self):
        # Same resolution as the promotion path (_RESOLVED_LANDING in
        # app/ingestion/datagov.py): state/district/market/commodity are
        # canonicalized on write (017/018 trigger), so the store's identity is
        # the resolved one, not the raw landing spelling. Spellings that no
        # alias row resolves are refused by design ("a row in market_alias,
        # never a guess here"), so only resolvable rows must be present.
        # Two stages keep the scan affordable: a raw-key match proves the
        # resolved identity is present too (same row, same resolution), so the
        # costly resolved probes only run on the raw-key misses (~1.6M rows),
        # not the whole 12.3M-row landing table. Stage 2 resolves each row once
        # (LATERAL) instead of re-running fpi_canonical_state in every probe.
        n = self._scalar(
            "WITH raw_missing AS ("
            "  SELECT p.state, p.district, p.mandi, p.commodity, p.variety, "
            "         p.grade, p.arrival_date "
            "  FROM public.mandi_prices p "
            "  WHERE p.modal_price > 0 "
            "  AND p.arrival_date IS NOT NULL "
            "  AND p.commodity IS NOT NULL AND p.mandi IS NOT NULL "
            "  AND NOT EXISTS ("
            "    SELECT 1 FROM market_intel.mandi_prices m "
            "    WHERE m.state_name = p.state "
            "    AND m.district_name IS NOT DISTINCT FROM p.district "
            "    AND m.market_name = p.mandi "
            "    AND m.commodity_name = p.commodity "
            "    AND m.variety IS NOT DISTINCT FROM p.variety "
            "    AND m.grade IS NOT DISTINCT FROM p.grade "
            "    AND m.arrival_date = p.arrival_date)), "
            "resolved AS ("
            "  SELECT p.*, s0.canon_state, s0.state_norm, "
            "         public.fpi_canonical_location('district', "
            "             s0.canon_state, p.district) AS canon_district, "
            "         public.fpi_canonical_location('market', "
            "             s0.canon_state, p.mandi) AS canon_market, "
            "         public.fpi_canonical_commodity(p.commodity) AS canon_commodity "
            "  FROM raw_missing p, LATERAL ("
            "    SELECT public.fpi_canonical_state(p.state) AS canon_state, "
            "           public.fpi_norm(public.fpi_canonical_state(p.state)) AS state_norm"
            "  ) s0) "
            "SELECT count(*) FROM resolved p "
            "WHERE (EXISTS ("
            "  SELECT 1 FROM market_intel.market_alias a "
            "  WHERE a.state_name = p.canon_state AND a.raw_name = p.mandi) "
            "OR EXISTS ("
            "  SELECT 1 FROM public.location_alias la "
            "  WHERE la.kind = 'market' "
            "  AND la.state_norm = p.state_norm "
            "  AND la.norm_key = public.fpi_norm(p.mandi))) "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM market_intel.mandi_prices m "
            "  WHERE m.state_name = p.canon_state "
            "  AND m.district_name IS NOT DISTINCT FROM p.canon_district "
            "  AND m.market_name = p.canon_market "
            "  AND m.commodity_name = p.canon_commodity "
            "  AND m.variety IS NOT DISTINCT FROM p.variety "
            "  AND m.grade IS NOT DISTINCT FROM p.grade "
            "  AND m.arrival_date = p.arrival_date)")
        self.assertEqual(
            n, 0,
            "%s valid, resolvable public.mandi_prices rows absent from "
            "market_intel.mandi_prices (promotion backlog: landed days never "
            "promoted)" % n)

    # ------------------------------------------------------------------
    # Planner: indexed (state, commodity, arrival_date) lookup
    # ------------------------------------------------------------------
    def test_state_commodity_date_lookup_uses_index(self):
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT state_name, commodity_name, max(arrival_date) "
                "FROM market_intel.mandi_prices "
                "WHERE arrival_date >= current_date - 90 "
                "GROUP BY 1, 2 ORDER BY max(arrival_date) DESC LIMIT 1")
            probe = cur.fetchone()
        self.assertIsNotNone(probe, "no recent rows to probe the planner with")
        state, commodity, latest = probe
        cur_ = self.conn.cursor()
        cur_.execute(
            "EXPLAIN (ANALYZE, BUFFERS) SELECT commodity_name, market_name, "
            "arrival_date, modal_price FROM market_intel.mandi_prices "
            "WHERE state_name = %s AND commodity_name = %s "
            "AND arrival_date = %s",
            (state, commodity, latest))
        plan = "\n".join(r[0] for r in cur_.fetchall())
        cur_.close()
        self.assertIn("idx_mandi_prices_state_commodity_date", plan,
                      "plan did not use the state/commodity/date index:\n%s" % plan)
        self.assertNotIn("Seq Scan", plan,
                         "full table scan for a state/commodity/date lookup:\n%s" % plan)


if __name__ == "__main__":
    unittest.main()
