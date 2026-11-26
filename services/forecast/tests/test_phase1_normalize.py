"""Phase 1 commodity-name normalization and canonical mapping tests."""
import unittest

from app.phase1.normalize import (
    COMMODITY_ALIAS_OVERRIDES,
    canonical_state,
    choose_canonical,
    group_by_norm,
    normalize_name,
)


class NormalizeTests(unittest.TestCase):
    def test_ragi_spellings_share_norm(self):
        self.assertEqual(
            normalize_name("Ragi (Finger Millet)"), normalize_name("Ragi(Finger Millet)"))
        self.assertEqual(normalize_name("Ragi (Finger Millet)"), "ragi(finger millet)")

    def test_ragi_maps_to_one_canonical_commodity(self):
        raws = [("Ragi (Finger Millet)", 652), ("Ragi(Finger Millet)", 11)]
        groups = group_by_norm(raws)
        self.assertEqual(len(groups), 1)
        (norm, variants), = groups.items()
        cid_norm = normalize_name(choose_canonical(variants))
        self.assertEqual(norm, cid_norm)

    def test_beans_exact_match_not_merged_with_substrings(self):
        beans = normalize_name("Beans")
        self.assertNotEqual(beans, normalize_name("Black Gram (Urd Beans)(Whole)"))
        self.assertNotEqual(beans, normalize_name("Bunch Beans"))
        self.assertNotEqual(beans, normalize_name("Soyabean"))

    def test_normalize_rules(self):
        self.assertEqual(normalize_name("  Tomato   "), "tomato")
        self.assertEqual(normalize_name("Onion --  Red"), "onion - red")
        self.assertEqual(normalize_name("Green Chilly.."), "green chilly.")
        self.assertEqual(normalize_name(None), "")
        self.assertEqual(normalize_name("A ( B ) C"), "a(b)c")

    def test_state_aliases(self):
        self.assertEqual(canonical_state("Keralam"), "Kerala")
        self.assertEqual(canonical_state("Uttrakhand"), "Uttarakhand")
        self.assertEqual(canonical_state("Karnataka"), "Karnataka")
        self.assertIsNone(canonical_state(None))

    def test_canonical_choice_most_frequent(self):
        self.assertEqual(
            choose_canonical([("B", 1), ("A", 3)]), "A")
        self.assertEqual(
            choose_canonical([("B", 2), ("A", 2)]), "A")  # tie -> alphabetical

    def test_curated_override_wins(self):
        variants = [("Ragi (Finger Millet)", 10), ("Ragi(Finger Millet)", 1)]
        chosen = COMMODITY_ALIAS_OVERRIDES.get("ragi(finger millet)")
        expected = chosen if chosen else choose_canonical(variants)
        self.assertEqual(expected, "Ragi (Finger Millet)")


try:
    import psycopg

    from app import config

    _DB = True
except Exception:  # pragma: no cover
    _DB = False


@unittest.skipUnless(_DB, "needs DATABASE_URL")
class NormSqlParityTests(unittest.TestCase):
    def test_sql_fpi_norm_matches_python(self):
        from app.phase1.normalize import normalize_name as py_norm

        with psycopg.connect(config.DATABASE_URL, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT commodity FROM mandi_prices "
                            "UNION SELECT DISTINCT state FROM mandi_prices "
                            "UNION SELECT DISTINCT mandi FROM mandi_prices LIMIT 3000")
                raws = [r[0] for r in cur.fetchall()]
                # fpi_norm takes a scalar text: unnest the array, one call per row.
                cur.execute("SELECT raw, fpi_norm(raw) "
                            "FROM unnest(%s::text[]) AS t(raw)", (raws,))
                pairs = cur.fetchall()
        for raw, sql_norm in pairs:
            self.assertEqual(py_norm(raw), sql_norm, f"mismatch on {raw!r}")


if __name__ == "__main__":
    unittest.main()
