"""Backfill market_intel.mandi_prices from the HuggingFace Agmarknet parquets.

Same source dataset as backfill_hf.py, but targeted at the permanent
market_intel schema (scripts/sql/001_create_market_intel_schema.sql):

- keeps district-level rows (the unique key includes district and source_file;
  public.mandi_prices collapses across districts via its coarser key)
- records source_file on every row for audit
- bulk-loads via COPY in batches of --batch-size (default 20000) rows instead
  of row-by-row upserts

Idempotent: each batch is INSERT ... ON CONFLICT DO NOTHING against
uq_mandi_price_record, and the (year, rows_done) checkpoint in
backfill_mi_state is committed only after the batch. A resumed run re-reads
from the last committed batch boundary; re-attempted rows conflict-skip, so a
crash can never duplicate rows.

Usage (from services/forecast/):
    DATABASE_URL=postgres://... .venv/bin/python scripts/backfill_market_intel.py \
        --years 2021,2022 --dir downloads
"""

import argparse
import datetime
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pyarrow.parquet as pq
import psycopg

from app.ingestion.datagov import canonical_commodity

BATCH = 20_000
PARQUET_COLUMNS = ["State", "District", "Market", "Commodity", "Variety", "Grade",
                   "Arrival_Date", "Min_Price", "Max_Price", "Modal_Price"]

STATE_TABLE = "backfill_mi_state"

ENSURE_STATE_TABLE = f"""
CREATE TABLE IF NOT EXISTS {STATE_TABLE} (
    year int PRIMARY KEY,
    rows_done bigint NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
)"""

INSERT_STAGING = """
INSERT INTO market_intel.mandi_prices
    (state, district, mandi, commodity, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file)
SELECT state, district, mandi, commodity, variety, grade,
       arrival_date, min_price, max_price, modal_price, source_file
FROM mi_stage
ON CONFLICT (state, district, mandi, commodity,
             variety, grade, arrival_date, source_file)
DO NOTHING"""


def norm_text(value: str) -> str:
    """Collapse whitespace like canonical_commodity; keep '' (not NULL) so every
    column of the unique key is non-NULL and ON CONFLICT matches reliably."""
    s = " ".join(str(value).split())
    if s != value:
        return s
    return value


def get_rows_done(cur, year: int) -> int:
    cur.execute(f"SELECT rows_done FROM {STATE_TABLE} WHERE year = %s", (year,))
    row = cur.fetchone()
    return int(row[0]) if row else 0


def mark_rows_done(cur, year: int, rows_done: int) -> None:
    cur.execute(
        f"""INSERT INTO {STATE_TABLE} (year, rows_done, updated_at)
            VALUES (%s, %s, now())
            ON CONFLICT (year) DO UPDATE
            SET rows_done = EXCLUDED.rows_done, updated_at = now()""",
        (year, rows_done),
    )


def backfill_year(conn, year: int, path: Path, batch_size: int = BATCH) -> None:
    table = pq.read_table(path)
    total = table.num_rows

    with conn.cursor() as cur:
        # Temp tables live for the whole session: drop any leftover from a
        # previous year before creating a clean one (DuplicateTable otherwise).
        cur.execute("DROP TABLE IF EXISTS mi_stage")
        cur.execute("CREATE TEMP TABLE mi_stage ("
                    "state text, district text, mandi text, "
                    "commodity text, variety text, grade text, "
                    "arrival_date date, min_price numeric, max_price numeric, "
                    "modal_price numeric, source_file text)")

    done = get_rows_done(conn.cursor(), year)
    i = done - done % batch_size
    print(f"[{year}] {total} rows, resuming at {i}", flush=True)

    source_file = path.name
    while i < total:
        j = min(i + batch_size, total)
        chunk = table.slice(i, j - i).select(PARQUET_COLUMNS).to_pydict()
        state, district, market = chunk["State"], chunk["District"], chunk["Market"]
        commodity, variety, grade = chunk["Commodity"], chunk["Variety"], chunk["Grade"]
        dates = chunk["Arrival_Date"]
        min_p, max_p, modal_p = chunk["Min_Price"], chunk["Max_Price"], chunk["Modal_Price"]

        with conn.transaction():
            with conn.cursor() as cur:
                with cur.copy(
                    "COPY mi_stage (state, district, mandi, "
                    "commodity, variety, grade, arrival_date, min_price, "
                    "max_price, modal_price, source_file) FROM STDIN"
                ) as cp:
                    for k in range(j - i):
                        cp.write_row((
                            norm_text(state[k]),
                            norm_text(district[k]),
                            norm_text(market[k]),
                            canonical_commodity(commodity[k]),
                            norm_text(variety[k]),
                            norm_text(grade[k]),
                            dates[k],
                            min_p[k], max_p[k], modal_p[k],
                            source_file,
                        ))
                cur.execute(INSERT_STAGING)
                mark_rows_done(cur, year, j)
        i = j
        print(f"[{year}] {i}/{total}", flush=True)

    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM market_intel.mandi_prices "
                    "WHERE arrival_date >= %s AND arrival_date < %s",
                    (datetime.date(year, 1, 1), datetime.date(year + 1, 1, 1)))
        stored = cur.fetchone()[0]
    print(f"[{year}] done: {stored} rows stored (source {total})", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", required=True, help="comma-separated years")
    ap.add_argument("--dir", default="downloads", help="directory with mandi_daily_<year>.parquet")
    ap.add_argument("--batch-size", type=int, default=BATCH,
                    help=f"rows per COPY batch / checkpoint (default {BATCH})")
    args = ap.parse_args()

    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("DATABASE_URL not set")

    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("SET synchronous_commit = off")
        with conn.cursor() as cur:
            cur.execute(ENSURE_STATE_TABLE)

        for year in [int(y) for y in args.years.split(",")]:
            path = Path(args.dir) / f"mandi_daily_{year}.parquet"
            if not path.exists():
                print(f"[{year}] file missing: {path}", flush=True)
                continue
            backfill_year(conn, year, path, args.batch_size)


if __name__ == "__main__":
    main()
