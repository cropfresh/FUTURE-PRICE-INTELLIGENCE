"""data.gov.in mandi price ingestion (resource 9ef84268-d588-465a-a308-a864a43d0070).

Notes from live testing (2026-11-19):
- The feed updates once per day; each record's arrival_date must be shown as
  "as reported on <date>", never as live.
- Server-side `filters[...]` returned 0 rows on every variant — filter in
  Postgres after ingestion instead.
- The API rate-limits (HTTP 429 "Rate limit exceeded"), so pagination pauses
  between pages and backs off with Retry-After on 429.
"""

import datetime as dt
import logging
import time

import httpx
import psycopg

from app import config
from app.phase1.normalize import (
    canonical_commodity as _canonical_commodity,
    canonical_state,
)

log = logging.getLogger(__name__)

# Commodity alias map (normalize_name -> canonical display name) loaded from the
# alias layer at job start; empty means the built-in spacing rule alone applies.
_COMMODITY_ALIASES: dict[str, str] = {}


def set_commodity_aliases(aliases: dict[str, str] | None) -> None:
    _COMMODITY_ALIASES.clear()
    _COMMODITY_ALIASES.update(aliases or {})

# The feed spells the same commodity both ways ("Paddy (Common)" in the
# archive, "Paddy(Common)" on some days), which would split history. Canonical
# form: single spaces between words, one space before '(', none before ')'.
# Mirrors public.fpi_canonical_commodity; the alias override map is loaded once
# by the ingest job through app.phase1.normalize.load_alias_maps.
def canonical_commodity(name: str) -> str:
    return _canonical_commodity(name, _COMMODITY_ALIASES)

UPsert = """
INSERT INTO public.mandi_prices
    (commodity, mandi, state, district, variety, grade, arrival_date,
     min_price, max_price, modal_price, source)
VALUES (%(commodity)s, %(mandi)s, %(state)s, %(district)s, %(variety)s, %(grade)s,
        %(arrival_date)s, %(min_price)s, %(max_price)s, %(modal_price)s, 'data.gov.in')
ON CONFLICT (commodity, mandi, arrival_date, variety, grade)
DO UPDATE SET
    district = EXCLUDED.district,
    min_price = EXCLUDED.min_price,
    max_price = EXCLUDED.max_price,
    modal_price = EXCLUDED.modal_price,
    ingested_at = now()
"""


def parse_arrival_date(raw: str) -> dt.date:
    return dt.datetime.strptime(raw.strip(), "%d/%m/%Y").date()


def _num(raw):
    # data.gov.in sends prices sometimes as strings, sometimes as bare ints
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return str(raw)
    raw = raw.strip()
    return raw or None


def normalize(rec: dict) -> dict | None:
    try:
        row = {
            "commodity": canonical_commodity(rec["commodity"]),
            "mandi": rec["market"].strip(),
            "state": canonical_state(rec["state"].strip()),
            "district": rec["district"].strip(),
            "variety": (rec.get("variety") or "").strip() or None,
            "grade": (rec.get("grade") or "").strip() or None,
            "arrival_date": parse_arrival_date(rec["arrival_date"]),
            "min_price": _num(rec.get("min_price")),
            "max_price": _num(rec.get("max_price")),
            "modal_price": _num(rec.get("modal_price")),
        }
    except (KeyError, ValueError) as e:
        log.warning("skipping malformed record %s: %s", rec, e)
        return None
    if config.INGEST_STATES and row["state"] not in config.INGEST_STATES:
        return None
    return row


def _touch_commodities(conn: psycopg.Connection, rows: list[dict], seen: dt.date) -> None:
    with conn.cursor() as cur:
        for r in rows:
            cur.execute(
                """INSERT INTO commodities (commodity, first_seen, last_seen)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (commodity) DO UPDATE SET last_seen = EXCLUDED.last_seen""",
                (r["commodity"], seen, seen),
            )


def upsert_rows(conn: psycopg.Connection, rows: list[dict]) -> int:
    if not rows:
        return 0
    _touch_commodities(conn, rows, max(r["arrival_date"] for r in rows))
    with conn.cursor() as cur:
        cur.executemany(UPsert, rows)
    return len(rows)


def fetch_page(client: httpx.Client, api_key: str, offset: int, limit: int) -> list[dict]:
    url = f"{config.DATA_GOV_BASE}"
    params = {"api-key": api_key, "limit": limit, "offset": offset, "format": "json"}
    last_error: str | None = None
    for attempt in range(config.MAX_RETRIES):
        wait = config.BACKOFF_BASE_SECONDS * (2**attempt)
        try:
            resp = client.get(url, params=params, timeout=40)
        except httpx.TransportError as e:
            # A transient read timeout used to abort the whole unattended daily
            # run (2026-12-05); retry with backoff like a 429.
            last_error = f"{type(e).__name__}: {e}"
            log.warning("transport error at offset %s (%s); retrying in %ss",
                        offset, last_error, wait)
            time.sleep(wait)
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                wait = max(wait, int(retry_after))
            last_error = f"HTTP {resp.status_code}"
            log.warning("%s at offset %s; backing off %ss",
                        last_error, offset, wait)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            raise RuntimeError(f"data.gov.in error: {data['error']}")
        return data.get("records", [])
    raise RuntimeError(
        f"fetch failed after {config.MAX_RETRIES} retries at offset {offset}: "
        f"{last_error or 'unknown error'}")


def ingest(
    api_key: str,
    conn: psycopg.Connection,
    start_offset: int = 0,
    max_pages: int | None = None,
    page_size: int = config.PAGE_SIZE,
) -> dict:
    """Pull pages from data.gov.in and upsert rows for the configured states.

    Full backfill: leave max_pages=None to walk the feed until exhausted.
    """
    if not api_key:
        raise RuntimeError("DATA_GOV_API_KEY is not set")
    # data.gov.in read-timeouts requests with httpx's default User-Agent
    # (verified 2026-11-19); a curl-style UA gets served normally.
    headers = {"User-Agent": "curl/8.5.0"}
    fetched = stored = pages = 0
    offset = start_offset
    with httpx.Client(headers=headers) as client:
        while max_pages is None or pages < max_pages:
            records = fetch_page(client, api_key, offset, page_size)
            if not records:
                break
            fetched += len(records)
            rows = [r for r in (normalize(rec) for rec in records) if r]
            stored += upsert_rows(conn, rows)
            pages += 1
            offset += len(records)
            log.info("page %s: offset now %s (%s fetched, %s stored)", pages, offset, fetched, stored)
            time.sleep(config.PAGE_PAUSE_SECONDS)
    return {"pages": pages, "fetched": fetched, "stored_for_states": stored, "next_offset": offset}
