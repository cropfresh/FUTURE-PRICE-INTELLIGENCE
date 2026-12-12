#!/usr/bin/env python3
"""Manual daily collector for market_intel.mandi_prices.

Replaces the old 06:30 IST scheduler (docker-compose `scheduler` service ->
run_daily.sh -> app.ingestion, which wrote public.mandi_prices). Run it by
hand whenever the laptop is on:

    ./scripts/daily_collect.sh

What one run does, in order:
  1. Ensures the log/state tables exist.
  2. FEED phase: pages the whole current data.gov.in feed (it carries only the
     latest day's records; date filters are ignored by the API). Records whose
     arrival_date falls in [fetch_from, today] are upserted with
     source_file = 'daily_YYYY-MM-DD'. fetch_from = min(max_date + 1, today - 3)
     so late/corrected rows for the last 3 days are always re-fetched.
  3. PARQUET phase (catch-up): if dates older than the live window are missing,
     reads the HuggingFace yearly parquets (cached on SSD, downloaded on
     demand) and inserts every row of [max_date + 1, today - 4] with the
     parquet filename as source_file. This recovers days missed while the
     laptop was off, up to what the archive snapshot carries (it was stale at
     2026-04-21 when built; gaps it cannot fill stay visible in the gap report).
  4. CONSOLIDATE phase (once): copies public.mandi_prices rows that are not in
     market_intel.mandi_prices across. Never touches the old table itself.
  5. VERIFICATION: prints today's status, gap report and per-year counts.

Everything is idempotent: feed rows use ON CONFLICT ... DO UPDATE only when a
price actually changed; parquet/consolidated rows use ON CONFLICT DO NOTHING.
Interrupted runs resume via market_intel.daily_import_state.
"""

import argparse
import datetime as dt
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "forecast"))

import psycopg  # noqa: E402

from app.phase1.normalize import (  # noqa: E402
    canonical_commodity,
    canonical_state,
    load_alias_maps,
)

LOG_FILE = ROOT / "logs" / "daily_collect.log"

# data.gov.in resource 9ef84268 (Agmarknet daily mandi prices).
FEED_URL = "https://api.data.gov.in/resource/9ef84268-d588-465a-a308-a864a43d0070"
FEED_PAGE_SIZE = 500          # page size the feed accepts
FEED_PAGE_PAUSE = 1.5         # seconds between pages (be polite to the API)
FEED_RETRIES = 3
FEED_BACKOFF_BASE = 5.0       # seconds; doubled per retry

HF_PARQUET_URL = ("https://huggingface.co/datasets/"
                  "sainath017/mandi-india-daily-prices-2001-2026/resolve/main/"
                  "data/mandi_daily_by_year/mandi_daily_{year}.parquet")
DOWNLOADS_DIR = ROOT / "services" / "forecast" / "downloads"
PARQUET_BATCH = 100_000

log = logging.getLogger("daily_collect")


def load_env() -> None:
    """Put ROOT/.env values into the environment (existing vars win)."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def canonical(text: str):
    """Trim + collapse whitespace, keep '' (the table stores '', never NULL,
    in key columns so ON CONFLICT always matches)."""
    return " ".join(str(text or "").split())


# normalize_name -> canonical display name; filled once per run from the alias
# layer (public.commodity_alias + public.commodity_master) before any phase
# writes, so ingestion and the write-time trigger agree on one spelling.
COMMODITY_ALIASES: dict[str, str] = {}


def commodity_name(text):
    """Canonical commodity spelling, alias layer first, spacing rule second."""
    return canonical_commodity(text, COMMODITY_ALIASES)


def to_price(value):
    """Numeric or NULL — missing stays NULL, never 0."""
    if value is None:
        return None
    s = str(value).strip().replace(",", "")
    if s in {"", "NA", "N/A", "-", "nan", "None"}:
        return None
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def parse_date(value):
    """Feed dates arrive as DD/MM/YYYY."""
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(str(value).strip(), fmt).date()
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------- database

ENSURE_TABLES = """
CREATE SCHEMA IF NOT EXISTS market_intel;
CREATE TABLE IF NOT EXISTS market_intel.daily_import_log (
    run_id                bigserial PRIMARY KEY,
    started_at            timestamptz NOT NULL DEFAULT now(),
    finished_at           timestamptz,
    date_from             date,
    date_to               date,
    rows_fetched          bigint,
    rows_inserted         bigint,
    rows_skipped_duplicate bigint,
    status                text NOT NULL,
    error_message         text
);
CREATE TABLE IF NOT EXISTS market_intel.daily_import_state (
    phase         text NOT NULL,
    unit          text NOT NULL,
    range_start   date NOT NULL,
    range_end     date NOT NULL,
    rows_fetched  bigint NOT NULL DEFAULT 0,
    rows_inserted bigint NOT NULL DEFAULT 0,
    rows_updated  bigint NOT NULL DEFAULT 0,
    status        text NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (phase, unit, range_start, range_end)
);
"""

FEED_UPSERT = """
INSERT INTO market_intel.mandi_prices
    (state_name, district_name, market_name, commodity_name, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT uq_mandi_price_record DO UPDATE SET
    min_price = excluded.min_price,
    max_price = excluded.max_price,
    modal_price = excluded.modal_price,
    loaded_at = now()
WHERE (mandi_prices.min_price, mandi_prices.max_price, mandi_prices.modal_price)
      IS DISTINCT FROM
      (excluded.min_price, excluded.max_price, excluded.modal_price)
RETURNING (xmax = 0) AS inserted
"""

PARQUET_INSERT = """
INSERT INTO market_intel.mandi_prices
    (state_name, district_name, market_name, commodity_name, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT ON CONSTRAINT uq_mandi_price_record DO NOTHING
"""

CONSOLIDATE_SQL = """
INSERT INTO market_intel.mandi_prices
    (state_name, district_name, market_name, commodity_name, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file)
SELECT coalesce(p.state, ''), coalesce(p.district, ''), p.mandi, p.commodity,
       coalesce(p.variety, ''), coalesce(p.grade, ''), p.arrival_date,
       p.min_price, p.max_price, p.modal_price,
       'migrated_public_' || p.source
FROM public.mandi_prices p
WHERE NOT EXISTS (
    SELECT 1 FROM market_intel.mandi_prices m
    WHERE m.market_name = p.mandi
      AND m.commodity_name = p.commodity
      AND m.arrival_date = p.arrival_date
      AND m.state_name = coalesce(p.state, '')
      AND m.district_name = coalesce(p.district, '')
      AND m.variety = coalesce(p.variety, '')
      AND m.grade = coalesce(p.grade, ''))
ON CONFLICT ON CONSTRAINT uq_mandi_price_record DO NOTHING
"""


def mark_state(cur, phase, unit, start, end, fetched, inserted, updated, status):
    cur.execute(
        """INSERT INTO market_intel.daily_import_state
               (phase, unit, range_start, range_end, rows_fetched,
                rows_inserted, rows_updated, status)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (phase, unit, range_start, range_end) DO UPDATE SET
               rows_fetched = excluded.rows_fetched,
               rows_inserted = excluded.rows_inserted,
               rows_updated = excluded.rows_updated,
               status = excluded.status,
               updated_at = now()""",
        (phase, unit, start, end, fetched, inserted, updated, status),
    )


# ------------------------------------------------------------- feed phase

FEED_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) cropfresh-daily-collect/1.0"}
FEED_TIMEOUT = 120


def fetch_page(url, params, attempt_limit=FEED_RETRIES):
    """GET one JSON page, retrying with backoff."""
    query = urllib.parse.urlencode(params)
    last_error = None
    for attempt in range(attempt_limit):
        try:
            request = urllib.request.Request(f"{url}?{query}", headers=FEED_HEADERS)
            with urllib.request.urlopen(request, timeout=FEED_TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            wait = FEED_BACKOFF_BASE * (2 ** attempt)
            log.warning("feed page failed (attempt %d/%d): %s — retry in %.0fs",
                        attempt + 1, attempt_limit, exc, wait)
            time.sleep(wait)
    raise RuntimeError(f"feed page failed after {attempt_limit} tries: {last_error}")


def feed_rows_in_window(api_key, states, date_from, date_to):
    """Yield (record, arrival_date) for every feed record inside the window."""
    offset, total = 0, None
    while True:
        data = fetch_page(FEED_URL, {
            "api-key": api_key, "format": "json", "limit": FEED_PAGE_SIZE,
            "offset": offset,
        })
        if total is None:
            total = int(data.get("total_count") or data.get("total") or 0)
            log.info("feed reports %d records", total)
            if total == 0:
                return
        records = data.get("records") or []
        for record in records:
            arrival = parse_date(record.get("arrival_date"))
            if arrival and date_from <= arrival <= date_to:
                if not states or canonical_state(record.get("state")) in states:
                    yield record, arrival
        offset += len(records)
        if not records or offset >= total:
            return
        time.sleep(FEED_PAGE_PAUSE)


def run_feed_phase(conn, api_key, states, date_from, date_to):
    """Upsert every in-window feed record. Returns (fetched, inserted, updated)."""
    fetched = inserted = updated = 0
    with conn.cursor() as cur:
        for record, arrival in feed_rows_in_window(api_key, states, date_from, date_to):
            row = (
                canonical_state(record.get("state")),
                canonical(record.get("district")),
                canonical(record.get("market")),
                commodity_name(record.get("commodity")),
                canonical(record.get("variety")),
                canonical(record.get("grade")),
                arrival,
                to_price(record.get("min_price")),
                to_price(record.get("max_price")),
                to_price(record.get("modal_price")),
                f"daily_{arrival.isoformat()}",
            )
            if not row[0] or not row[2] or not row[3]:
                continue  # unusable record: no state, market or commodity
            cur.execute(FEED_UPSERT, row)
            fetched += 1
            result = cur.fetchone()
            if result is None:
                continue  # conflict, values unchanged
            if result[0]:
                inserted += 1
            else:
                updated += 1
            if fetched % FEED_PAGE_SIZE == 0:
                log.info("feed: %d records upserted so far", fetched)
        mark_state(cur, "feed", "feed", date_from, date_to,
                   fetched, inserted, updated, "done")
    conn.commit()
    log.info("feed phase: %d fetched, %d inserted, %d updated",
             fetched, inserted, updated)
    return fetched, inserted, updated


# ----------------------------------------------------------- parquet phase

def ensure_parquet(year):
    """Cached yearly parquet path, downloaded on demand."""
    path = DOWNLOADS_DIR / f"mandi_daily_{year}.parquet"
    if path.exists() and path.stat().st_size > 0:
        return path
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    url = HF_PARQUET_URL.format(year=year)
    last_error = None
    for attempt in range(FEED_RETRIES):
        try:
            log.info("downloading %s", url)
            with urllib.request.urlopen(url, timeout=300) as resp, \
                    open(path, "wb") as out:
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
            return path
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = exc
            time.sleep(FEED_BACKOFF_BASE * (2 ** attempt))
    raise RuntimeError(f"parquet download failed for {year}: {last_error}")


def run_parquet_phase(conn, date_from, date_to):
    """Catch-up: insert missing older days from the HF yearly parquets."""
    import pyarrow.parquet as pq

    total_inserted = 0
    years = sorted({d.year for d in
                    (date_from + dt.timedelta(n) for n in
                     range((date_to - date_from).days + 1))})
    for year in years:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT status FROM market_intel.daily_import_state
                   WHERE phase = 'parquet' AND unit = %s
                     AND range_start = %s AND range_end = %s AND status = 'done'""",
                (str(year), date_from, date_to))
            if cur.fetchone():
                log.info("parquet %d: already done for this range, skipping", year)
                continue

        try:
            path = ensure_parquet(year)
        except RuntimeError as exc:
            log.error("%s — continuing with next year", exc)
            with conn.cursor() as cur:
                mark_state(cur, "parquet", str(year), date_from, date_to,
                           0, 0, 0, "failed")
            conn.commit()
            continue

        table = pq.read_table(path)
        cols = {name: table.column(name).to_pylist() for name in
                ("State", "District", "Market", "Commodity", "Variety", "Grade",
                 "Arrival_Date", "Min_Price", "Max_Price", "Modal_Price")}
        fetched = inserted = 0
        cur = conn.cursor()
        for i in range(table.num_rows):
            arrival = cols["Arrival_Date"][i]
            if hasattr(arrival, "date"):
                arrival = arrival.date()
            elif isinstance(arrival, str):
                arrival = parse_date(arrival)
            if not arrival or not (date_from <= arrival <= date_to):
                continue
            cur.execute(PARQUET_INSERT, (
                canonical_state(cols["State"][i]),
                canonical(cols["District"][i]),
                canonical(cols["Market"][i]),
                commodity_name(cols["Commodity"][i]),
                canonical(cols["Variety"][i]),
                canonical(cols["Grade"][i]),
                arrival,
                to_price(cols["Min_Price"][i]),
                to_price(cols["Max_Price"][i]),
                to_price(cols["Modal_Price"][i]),
                path.name,
            ))
            fetched += 1
            inserted += cur.rowcount
            if fetched % PARQUET_BATCH == 0:
                conn.commit()
                log.info("parquet %d: %d rows inserted so far", year, inserted)
        mark_state(cur, "parquet", str(year), date_from, date_to,
                   fetched, inserted, 0, "done")
        cur.close()
        conn.commit()
        total_inserted += inserted
        log.info("parquet %d: %d fetched, %d inserted", year, fetched, inserted)
    return total_inserted


# ------------------------------------------------------- consolidate phase

def run_consolidate_phase(conn):
    """One-time copy of public.mandi_prices rows missing from market_intel."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT status FROM market_intel.daily_import_state
               WHERE phase = 'consolidate' AND unit = 'public_table'
                 AND range_start = %s AND range_end = %s AND status = 'done'""",
            (dt.date(2020, 1, 1), dt.date.today()))
        if cur.fetchone():
            log.info("consolidate: already done, skipping")
            return 0
        cur.execute(CONSOLIDATE_SQL)
        copied = cur.rowcount
        mark_state(cur, "consolidate", "public_table",
                   dt.date(2020, 1, 1), dt.date.today(), copied, copied, 0, "done")
    conn.commit()
    log.info("consolidate: %d rows copied from public.mandi_prices", copied)
    return copied


# ---------------------------------------------------------- verification

GAP_REPORT = """
SELECT d::date AS missing_date
FROM generate_series(%s, %s, INTERVAL '1 day') d
WHERE NOT EXISTS (
    SELECT 1 FROM market_intel.mandi_prices m WHERE m.arrival_date = d::date)
ORDER BY 1
"""


def verify(conn, rows_inserted_this_run):
    today = dt.date.today()
    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
        latest = cur.fetchone()[0]
        cur.execute("""SELECT count(*) FROM market_intel.mandi_prices
                       WHERE arrival_date = %s""", (today,))
        rows_today = cur.fetchone()[0]
        cur.execute("""SELECT count(DISTINCT commodity_name),
                              count(DISTINCT market_name)
                       FROM market_intel.mandi_prices
                       WHERE arrival_date = %s""", (today,))
        n_commodities, n_markets = cur.fetchone()
        cur.execute("SELECT count(*) FROM market_intel.mandi_prices")
        total = cur.fetchone()[0]
        cur.execute(GAP_REPORT, (dt.date(2020, 1, 1), today))
        missing = [r[0] for r in cur.fetchall()]
        cur.execute("""SELECT to_char(arrival_date, 'YYYY') AS yr, count(*)
                       FROM market_intel.mandi_prices
                       WHERE arrival_date >= '2020-01-01'
                       GROUP BY 1 ORDER BY 1""")
        per_year = cur.fetchall()

    print("\n================ DAILY COLLECT REPORT ================")
    print(f"Today: {today}   Latest arrival_date in table: {latest}")
    print(f"Rows inserted this run: {rows_inserted_this_run}")
    print(f"Rows for today ({today}): {rows_today}")
    print(f"Commodities today: {n_commodities}   Markets today: {n_markets}")
    if missing:
        by_year = {}
        for day in missing:
            by_year.setdefault(day.year, []).append(day)
        print(f"Missing dates since 2020-01-01: {len(missing)} "
              f"(first {min(missing)}, last {max(missing)})")
        for year, days in sorted(by_year.items()):
            sample = ", ".join(str(d) for d in days[:4])
            more = " …" if len(days) > 4 else ""
            print(f"  {year}: {len(days)} missing ({sample}{more})")
    else:
        print("Missing dates since 2020-01-01: none")
    print(f"Total rows: {total}")
    print("Per-year counts:")
    for year, count in per_year:
        print(f"  {year}: {count}")
    if rows_today:
        print("TODAY IMPORTED")
    else:
        print("TODAY NOT YET PUBLISHED (run again later today or tomorrow)")
    print("======================================================\n")
    return rows_today > 0


# ------------------------------------------------------------------- main

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="date_from", type=dt.date.fromisoformat,
                        help="override fetch window start (ISO date)")
    parser.add_argument("--to", dest="date_to", type=dt.date.fromisoformat,
                        help="override fetch window end (ISO date)")
    parser.add_argument("--skip-consolidate", action="store_true",
                        help="do not copy public.mandi_prices across")
    parser.add_argument("--dry-run", action="store_true",
                        help="report what would be fetched; write nothing")
    args = parser.parse_args()

    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)],
    )

    load_env()
    api_key = (os.environ.get("DATA_GOV_API_KEY") or "").strip().strip('"')
    raw_states = os.environ.get("INGEST_STATES", "").strip()
    if raw_states.upper() in {"", "ALL"}:
        states = None  # no filter; ALL is the sentinel for every state
    else:
        states = [s.strip() for s in raw_states.split(",") if s.strip()] or None

    database_url = os.environ.get("DATABASE_URL",
                                  "postgres://cropfresh@127.0.0.1:5433/market_intel")
    if ":5432/" in database_url:
        log.error("DATABASE_URL points at port 5432 (the wrong cluster); fix .env")
        return 2
    conn = psycopg.connect(database_url, autocommit=False)

    # Map incoming spellings against the live alias layer so rows land canonical
    # even before the write-time trigger sees them (empty map pre-017).
    _, commodity_aliases = load_alias_maps(conn)
    COMMODITY_ALIASES.update(commodity_aliases)
    log.info("alias layer: %d commodity aliases loaded", len(COMMODITY_ALIASES))

    today = dt.date.today()
    with conn.cursor() as cur:
        cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
        max_date = cur.fetchone()[0]
        cur.execute("SELECT setting FROM pg_settings WHERE name = 'data_directory'")
        data_dir = cur.fetchone()[0]
    if "/tmp" in data_dir or "tmpfs" in data_dir:
        log.error("data directory %s is not the permanent SSD cluster — aborting", data_dir)
        return 2
    log.info("database: %s (max arrival_date %s)",
             data_dir, max_date or "empty")

    date_to = args.date_to or today
    date_from = args.date_from or min(
        (max_date + dt.timedelta(days=1)) if max_date else dt.date(2020, 1, 1),
        today - dt.timedelta(days=3))
    log.info("fetch window: %s .. %s", date_from, date_to)

    if args.dry_run:
        counts = {}
        for record, arrival in feed_rows_in_window(api_key, states, date_from, date_to):
            counts[arrival] = counts.get(arrival, 0) + 1
        for day in sorted(counts):
            print(f"  {day}: {counts[day]} feed records would be upserted")
        print(f"DRY RUN: {sum(counts.values())} feed records in window "
              f"{date_from}..{date_to}; parquet catch-up would cover "
              f"[{date_from}, {date_to - dt.timedelta(days=4)}] "
              f"where the archive snapshot has data.")
        return 0

    with conn.cursor() as cur:
        cur.execute(ENSURE_TABLES)
    conn.commit()

    with conn.cursor() as cur:
        cur.execute("""INSERT INTO market_intel.daily_import_log
                       (date_from, date_to, status) VALUES (%s, %s, 'running')
                       RETURNING run_id""", (date_from, date_to))
        run_id = cur.fetchone()[0]
    conn.commit()
    log.info("run %d started", run_id)

    status, error_message = "ok", None
    inserted_total = 0
    try:
        try:
            feed_fetched, feed_inserted, feed_updated = run_feed_phase(
                conn, api_key, states, date_from, date_to)
            inserted_total += feed_inserted
            if feed_updated:
                log.info("corrections applied to %d existing rows", feed_updated)
        except RuntimeError as exc:
            # Feed down: log it, keep catching up from the parquet archive.
            status = "partial"
            error_message = f"feed phase: {exc}"
            log.error("%s — continuing with parquet catch-up", exc)

        catchup_to = date_to - dt.timedelta(days=4)
        if date_from <= catchup_to:
            inserted_total += run_parquet_phase(conn, date_from, catchup_to)

        if not args.skip_consolidate:
            inserted_total += run_consolidate_phase(conn)
    except RuntimeError as exc:
        status, error_message = "error", str(exc)
        log.error("run %d failed: %s", run_id, exc)

    with conn.cursor() as cur:
        cur.execute(
            """SELECT coalesce(sum(rows_fetched), 0), coalesce(sum(rows_inserted), 0),
                      coalesce(sum(rows_updated), 0)
               FROM market_intel.daily_import_state
               WHERE updated_at >= (SELECT started_at
                                    FROM market_intel.daily_import_log
                                    WHERE run_id = %s)""", (run_id,))
        fetched, inserted, updated = cur.fetchone()
        cur.execute(
            """UPDATE market_intel.daily_import_log
               SET finished_at = now(), rows_fetched = %s,
                   rows_inserted = %s, rows_skipped_duplicate = %s,
                   status = %s, error_message = %s
               WHERE run_id = %s""",
            (fetched, inserted, max(fetched - inserted - updated, 0),
             status, error_message, run_id))
    conn.commit()
    conn.close()

    today_ok = verify(psycopg.connect(database_url), inserted_total)
    if status == "error":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
