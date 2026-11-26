"""One-time merge of commodity-name whitespace variants.

"Paddy(Common)" and "Paddy (Common)" are the same commodity; the drift splits
hit-rate history and forecast series. This rewrites every row whose commodity
is not already canonical (app.ingestion.datagov.canonical_commodity) to the
canonical spelling. Rows that would collide with an existing canonical row on
a unique key are deleted first (mandi_prices, price_forecasts).

Idempotent: re-running finds nothing to do.

Usage: .venv/bin/python (from services/forecast) scripts/merge_commodity_names.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402
from app.ingestion.datagov import canonical_commodity  # noqa: E402

# Tables carrying a commodity column. UNIQUE_TABLES get exact-duplicate
# cleanup against the canonical spelling before the rename.
UNIQUE_TABLES = {
    "mandi_prices": "(commodity, mandi, arrival_date, variety, grade)",
    "price_forecasts": "(commodity, mandi, forecast_for_date, generated_at)",
}
PLAIN_TABLES = ["commodities", "model_selection", "recommendation_log",
                "forecast_evaluations"]


def run() -> dict:
    report = {}
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT DISTINCT commodity FROM public.mandi_prices""")
        names = [r[0] for r in cur.fetchall()]
        # Map variant -> canonical, resolving chains (A -> B -> C becomes A -> C).
        renames = {}
        for n in names:
            c = canonical_commodity(n)
            # Resolve chains: if the canonical name is itself a variant, follow it.
            while c in names and canonical_commodity(c) != c:
                c = canonical_commodity(c)
            if c != n:
                renames[n] = c
        if not renames:
            return {"renames": {}, "tables": {}}
        print("renames:", renames)
        olds = list(renames)
        news = [renames[o] for o in olds]

        for table, key in UNIQUE_TABLES.items():
            # Drop variant rows that are exact duplicates of a canonical row.
            cols = key.strip("()").split(", ")
            joined = " AND ".join(f"a.{c} IS NOT DISTINCT FROM b.{c}" for c in cols
                                  if c != "commodity")
            cur.execute(
                f"""DELETE FROM {table} a
                    USING {table} b
                    WHERE a.commodity = ANY(%s)
                      AND b.commodity = ANY(%s)
                      AND {joined}""",
                (olds, news),
            )
            report[table + ":duplicates_dropped"] = cur.rowcount
        for table in PLAIN_TABLES + list(UNIQUE_TABLES):
            cur.execute("SELECT 1 FROM information_schema.columns WHERE table_name=%s AND column_name='commodity'", (table,))
            if not cur.fetchone():
                report[table] = "no-commodity-column"
                continue
            total = 0
            for old, new in renames.items():
                cur.execute(f"UPDATE {table} SET commodity = %s WHERE commodity = %s", (new, old))
                total += cur.rowcount
            report[table] = total
        conn.commit()
    return {"renames": renames, "tables": report}


if __name__ == "__main__":
    print(run())
