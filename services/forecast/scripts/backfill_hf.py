"""Backfill historical mandi prices from the HuggingFace Agmarknet dump.

Dataset: sainath017/mandi-india-daily-prices-2001-2026 (GODL-India licence).
Yearly parquet files, schema maps directly onto mandi_prices.
Idempotent: ON CONFLICT DO NOTHING; checkpointed by (year, row offset) in backfill_hf_state.

Usage: python scripts/backfill_hf.py [--years 2025,2026] [--dir /tmp/mandi-backfill]
"""
import argparse
import datetime as dt
import io
import os
import sys

import pyarrow.parquet as pq

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import DATABASE_URL  # noqa: E402
from app.db import connect  # noqa: E402
from app.ingestion.datagov import canonical_commodity  # noqa: E402

STATE_TABLE = "backfill_hf_state"
BATCH = 20_000

INSERT = """
    INSERT INTO public.mandi_prices (commodity, mandi, state, district, variety, grade,
                              arrival_date, min_price, max_price, modal_price, source)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'agmarknet-hf')
    ON CONFLICT (commodity, mandi, arrival_date, variety, grade) DO NOTHING
"""


def ensure_state_table(conn):
    with conn.cursor() as cur:
        cur.execute(
            f"CREATE TABLE IF NOT EXISTS {STATE_TABLE} ("
            "year int PRIMARY KEY, rows_done bigint NOT NULL DEFAULT 0, updated_at timestamptz NOT NULL DEFAULT now())"
        )


def rows_done(conn, year):
    with conn.cursor() as cur:
        cur.execute(f"SELECT rows_done FROM {STATE_TABLE} WHERE year = %s", (year,))
        r = cur.fetchone()
        return r[0] if r else 0


def mark(conn, year, n):
    with conn.cursor() as cur:
        cur.execute(
            f"INSERT INTO {STATE_TABLE} (year, rows_done, updated_at) VALUES (%s, %s, now()) "
            f"ON CONFLICT (year) DO UPDATE SET rows_done = %s, updated_at = now()",
            (year, n, n),
        )


def norm(v, max_len):
    if v is None:
        return None
    v = str(v).strip()
    return v[:max_len] or None


def backfill_year(conn, year, data_dir):
    path = os.path.join(data_dir, f"mandi_daily_{year}.parquet")
    if not os.path.exists(path):
        print(f"[{year}] file missing: {path}", flush=True)
        return
    table = pq.read_table(path)
    total = table.num_rows
    df_cols = table.select(
        ["State", "District", "Market", "Commodity", "Variety", "Grade",
         "Arrival_Date", "Min_Price", "Max_Price", "Modal_Price"]
    ).to_pydict()
    n_cols = list(df_cols.values())
    done = rows_done(conn, year)
    print(f"[{year}] {total} rows, resuming at {done}", flush=True)
    inserted = 0
    i = done - (done % BATCH)
    while i < total:
        j = min(i + BATCH, total)
        with conn.cursor() as cur:
            for k in range(i, j):
                date = n_cols[6][k]
                cur.execute(INSERT, (
                    canonical_commodity(norm(n_cols[3][k], 120)),
                    norm(n_cols[2][k], 160), norm(n_cols[0][k], 80),
                    norm(n_cols[1][k], 120), norm(n_cols[4][k], 120), norm(n_cols[5][k], 120),
                    date if isinstance(date, dt.date) else dt.date.fromisoformat(str(date)[:10]),
                    n_cols[7][k], n_cols[8][k], n_cols[9][k],
                ))
        conn.commit()
        mark(conn, year, j)
        conn.commit()
        i = j
        done = j
        if (j // BATCH) % 50 == 0:
            print(f"[{year}] {j}/{total}", flush=True)
    print(f"[{year}] done at row {done} (inserted skipped-if-existing not counted)", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", default="2025,2026")
    ap.add_argument("--dir", default="/tmp/mandi-backfill")
    args = ap.parse_args()
    conn = connect()
    try:
        ensure_state_table(conn)
        conn.commit()
        for y in [int(y) for y in args.years.split(",")]:
            backfill_year(conn, y, args.dir)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
