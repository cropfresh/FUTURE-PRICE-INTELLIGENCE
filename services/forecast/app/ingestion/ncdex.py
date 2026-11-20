"""NCDEX EOD bhavcopy ingestion.

Working URL (verified 2026-11-19):
    https://www.ncdex.com/markets/bhavcopy?file_type_both=final&type_both=bhavcopy
        &bhavcopy_for=both&filedate_both=<YYYY-MM-DD>&format_both=csv_file
Returns a zip containing `FO_<DDMMYY>_FINAL.csv` with FUTCOM rows:
symbol, expiry (MM/DD/YYYY), closing price in RS/QUINTAL, traded quantity, etc.

Futures contract prices are exchange-traded contract prices — stored in
`futures_prices`, never presented as mandi/farmer prices or forecasts.
"""

import csv
import datetime as dt
import io
import logging
import zipfile

import httpx
import psycopg

log = logging.getLogger(__name__)

BHAVCOPY_URL = "https://www.ncdex.com/markets/bhavcopy"
HEADERS = {"User-Agent": "curl/8.5.0"}

Upsert = """
INSERT INTO futures_prices (commodity, exchange, contract_expiry, price, trade_date, source)
VALUES (%(commodity)s, 'NCDEX', %(contract_expiry)s, %(price)s, %(trade_date)s, 'NCDEX-bhavcopy')
ON CONFLICT (commodity, contract_expiry, trade_date)
DO UPDATE SET price = EXCLUDED.price
"""


def bhavcopy_url(trade_date: dt.date) -> str:
    return (
        f"{BHAVCOPY_URL}?file_type_both=final&type_both=bhavcopy"
        f"&bhavcopy_for=both&filedate_both={trade_date.isoformat()}&format_both=csv_file"
    )


def parse_fo_csv(raw: bytes) -> list[dict]:
    """Extract FUTCOM rows from the FO csv inside the bhavcopy zip."""
    out = []
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig", errors="replace")))
    for rec in reader:
        if (rec.get("Instrument Type") or "").strip() != "FUTCOM":
            continue
        try:
            out.append({
                "commodity": rec["Symbol"].strip(),
                "contract_expiry": dt.datetime.strptime(
                    rec["ExpiryDate"].strip(), "%m/%d/%Y").date(),
                "price": (rec["Closing Price"] or "").strip(),
                "measure": (rec.get("Measure") or "").strip(),
            })
        except (KeyError, ValueError) as e:
            log.warning("skipping malformed futures row: %s (%s)", rec, e)
    return out


def fetch_bhavcopy(trade_date: dt.date, client: httpx.Client | None = None) -> list[dict]:
    own = client is None
    client = client or httpx.Client(headers=HEADERS)
    try:
        resp = client.get(bhavcopy_url(trade_date), timeout=60)
        resp.raise_for_status()
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            for name in zf.namelist():
                if name.upper().endswith(".CSV") and name.upper().startswith("FO_"):
                    return parse_fo_csv(zf.read(name))
        log.warning("no FO csv found in bhavcopy zip for %s", trade_date)
        return []
    finally:
        if own:
            client.close()


def ingest_day(conn: psycopg.Connection, trade_date: dt.date,
               client: httpx.Client | None = None) -> int:
    rows = [r for r in fetch_bhavcopy(trade_date, client) if r["price"]]
    if not rows:
        return 0
    with conn.cursor() as cur:
        cur.executemany(
            Upsert,
            [{**r, "trade_date": trade_date} for r in rows],
        )
    return len(rows)
