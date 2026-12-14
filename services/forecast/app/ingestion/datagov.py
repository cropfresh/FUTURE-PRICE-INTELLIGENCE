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
import json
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

# The API and the forecast trainers read market_intel.mandi_prices (the
# canonical store); public.mandi_prices above stays the raw landing table.
#
# One day of landing rows, resolved to canonical market identity. The feed names
# a mandi by whatever spelling it used that day ("Valia", "Valia APMC"); the
# store names it once.
#
# Two maps answer "which market is this spelling?" and the write path needs both:
#
#   * public.location_alias — the map the store's own BEFORE INSERT trigger
#     (market_intel.fpi_normalize_prices) applies to every row, keyed by
#     fpi_norm(state) + fpi_norm(raw). Its function falls back to the raw
#     spelling, so a row it does not know is stored as a market of its own.
#   * market_intel.market_alias — the K2 identity map, keyed exactly as its
#     primary key defines it, (state_name, raw_name), resolving to market_master.
#
# Measured on the 30 days to 2026-12-14 (3,084 spellings, 113,964 landing rows):
# 2,343 spellings are in both maps, 82 only in location_alias, 284 only in
# market_alias, and 375 (2,899 rows, 2.5%) in neither. Resolving on one map alone
# would refuse 82 or 284 spellings the store files correctly today; resolving on
# neither would keep writing raw spellings. So: is_resolved = either map knows it.
#
# When both maps know a spelling and disagree, the store keeps location_alias'
# answer — its trigger is the last word on the row — so market_name is that
# function's result. The disagreement is the alias layer's to settle and is
# reported by conflicts(); a write path that silently preferred the other name
# would store a name the store does not actually use.
#
# unresolved_spellings() reports what neither map knows: those rows are refused
# rather than stored raw.
#
# district_name is resolved the way the store's trigger resolves it (canonical
# state first): the business key then carries the spellings the store actually
# holds, so the anti-joins and the dupe log compare like with like.
_RESOLVED_LANDING = """
SELECT public.fpi_canonical_state(p.state) AS state,
       public.fpi_canonical_location('district',
                                     public.fpi_canonical_state(p.state),
                                     p.district) AS district,
       public.fpi_canonical_location('market',
                                     public.fpi_canonical_state(p.state),
                                     p.mandi) AS market_name,
       p.commodity, p.variety, p.grade, p.arrival_date,
       p.min_price, p.max_price, p.modal_price, p.ingested_at,
       a.market_id,
       (a.market_id IS NOT NULL OR EXISTS (
           SELECT 1 FROM public.location_alias la
            WHERE la.kind = 'market'
              AND la.state_norm = public.fpi_norm(public.fpi_canonical_state(p.state))
              AND la.norm_key = public.fpi_norm(p.mandi)
       )) AS is_resolved
FROM public.mandi_prices p
LEFT JOIN market_intel.market_alias a
       ON a.state_name = public.fpi_canonical_state(p.state)
      AND a.raw_name = p.mandi
WHERE p.arrival_date = %(arrival_date)s
  AND p.arrival_date IS NOT NULL
  AND p.modal_price > 0
"""

# Landing rows whose business key the canonical store already holds are refused
# by the anti-join below, and this statement is what keeps them honest: the row,
# its prices and its source file land in ingest_dupe_log with kept_id pointing at
# the survivor and a reason saying whether the prices agree.
#
# The two guards below keep re-runs and retries out of the ledger: a second pass
# over the same feed re-offers every key with the same source file and is not a
# duplicate of anything, it is the same data. A genuine second source for the key
# does exist — 019's archive shows all 6,637 rows it removed came from a source
# file other than the survivor's — so "already recorded for this kept row from
# this file" is the exact test, not "same file as the survivor".
_ARCHIVE_EXISTING = (
    """
WITH landed AS (
"""
    + _RESOLVED_LANDING
    + """
),
present AS (
    SELECT DISTINCT ON (state_name, district_name, market_name, commodity_name,
                        variety, grade)
           id, state_name, district_name, market_name, commodity_name, variety,
           grade, min_price, max_price, modal_price, source_file
    FROM market_intel.mandi_prices
    WHERE arrival_date = %(arrival_date)s
    ORDER BY state_name, district_name, market_name, commodity_name, variety,
             grade, loaded_at, id
)
INSERT INTO market_intel.ingest_dupe_log
    (state_name, district_name, market_name, commodity_name, variety, grade,
     arrival_date, min_price, max_price, modal_price, source_file, kept_id, reason)
SELECT l.state, l.district, l.market_name, l.commodity, l.variety, l.grade,
       l.arrival_date, l.min_price, l.max_price, l.modal_price, %(source_file)s,
       k.id,
       CASE WHEN l.min_price   IS NOT DISTINCT FROM k.min_price
             AND l.max_price   IS NOT DISTINCT FROM k.max_price
             AND l.modal_price IS NOT DISTINCT FROM k.modal_price
            THEN 'identical' ELSE 'price_differs' END
FROM landed l
JOIN present k
       ON k.state_name     = l.state
      AND k.district_name  = l.district
      AND k.market_name    = l.market_name
      AND k.commodity_name = l.commodity
      AND k.variety IS NOT DISTINCT FROM l.variety
      AND k.grade   IS NOT DISTINCT FROM l.grade
WHERE l.is_resolved
  AND k.source_file IS DISTINCT FROM %(source_file)s
  AND NOT EXISTS (
      SELECT 1 FROM market_intel.ingest_dupe_log seen
       WHERE seen.kept_id = k.id AND seen.source_file = %(source_file)s
  )
"""
)

# Insert the resolved rows. Same idempotent anti-join as db/migrations/014, so a
# re-run of a day adds only the rows the canonical store is missing.
#
# Two feed spellings can resolve to one canonical market on one day (that is the
# fragmentation this story closes), so the landing set is ranked per business key
# and only the first row is offered to the canonical store. The rest are
# within-batch duplicates: they are written to ingest_dupe_log against the id the
# insert just returned, so a dropped row is still accounted for. Rows for keys
# that already existed are not revisited here — _ARCHIVE_EXISTING logged them.
CanonicalUpsert = (
    """
WITH landed AS (
"""
    + _RESOLVED_LANDING
    + """
),
ranked AS (
    SELECT l.*,
           row_number() OVER (
               PARTITION BY l.state, l.district, l.market_name, l.commodity,
                            l.variety, l.grade
               ORDER BY l.ingested_at, l.min_price, l.modal_price
           ) AS rn
    FROM landed l
    WHERE l.is_resolved
),
ins AS (
    INSERT INTO market_intel.mandi_prices
        (state_name, district_name, market_name, commodity_name, variety, grade,
         arrival_date, min_price, max_price, modal_price, source_file)
    SELECT r.state, r.district, r.market_name, r.commodity, r.variety, r.grade,
           r.arrival_date, r.min_price, r.max_price, r.modal_price, %(source_file)s
    FROM ranked r
    WHERE r.rn = 1
      AND NOT EXISTS (
          SELECT 1 FROM market_intel.mandi_prices m
          WHERE m.state_name     = r.state
            AND m.district_name  = r.district
            AND m.market_name    = r.market_name
            AND m.commodity_name = r.commodity
            AND m.variety IS NOT DISTINCT FROM r.variety
            AND m.grade   IS NOT DISTINCT FROM r.grade
            AND m.arrival_date   = r.arrival_date
      )
    ON CONFLICT DO NOTHING
    RETURNING id, state_name, district_name, market_name, commodity_name,
              variety, grade, min_price, max_price, modal_price
),
logged AS (
    INSERT INTO market_intel.ingest_dupe_log
        (state_name, district_name, market_name, commodity_name, variety, grade,
         arrival_date, min_price, max_price, modal_price, source_file, kept_id, reason)
    SELECT r.state, r.district, r.market_name, r.commodity, r.variety, r.grade,
           r.arrival_date, r.min_price, r.max_price, r.modal_price, %(source_file)s,
           i.id,
           CASE WHEN r.min_price   IS NOT DISTINCT FROM i.min_price
                 AND r.max_price   IS NOT DISTINCT FROM i.max_price
                 AND r.modal_price IS NOT DISTINCT FROM i.modal_price
                THEN 'identical' ELSE 'price_differs' END
    FROM ranked r
    JOIN ins i
           ON i.state_name     = r.state
          AND i.district_name  = r.district
          AND i.market_name    = r.market_name
          AND i.commodity_name = r.commodity
          AND i.variety IS NOT DISTINCT FROM r.variety
          AND i.grade   IS NOT DISTINCT FROM r.grade
    WHERE r.rn > 1
    RETURNING 1
)
SELECT (SELECT count(*) FROM ins) AS inserted,
       (SELECT count(*) FROM logged) AS logged
"""
)

# Spellings the feed sent that market_alias cannot resolve, for one day: the
# (state, raw market) pairs and how many rows each carried. Reported by
# upsert_rows; the fix is a row in market_alias, never a guess here.
UnresolvedSpellings = """
SELECT public.fpi_canonical_state(p.state), p.mandi, count(*)
FROM public.mandi_prices p
WHERE p.arrival_date = %(arrival_date)s
  AND p.arrival_date IS NOT NULL
  AND p.modal_price > 0
  AND NOT EXISTS (
      SELECT 1 FROM market_intel.market_alias a
      WHERE a.state_name = public.fpi_canonical_state(p.state)
        AND a.raw_name = p.mandi
  )
  AND NOT EXISTS (
      SELECT 1 FROM public.location_alias la
      WHERE la.kind = 'market'
        AND la.state_norm = public.fpi_norm(public.fpi_canonical_state(p.state))
        AND la.norm_key = public.fpi_norm(p.mandi)
  )
GROUP BY 1, 2
ORDER BY count(*) DESC, p.mandi
"""

# Spellings both maps know but file under different names. The store keeps
# location_alias' answer (its trigger is the last word), so these are not a write
# error — they are the alias layer telling two different stories about one market,
# and whoever maintains market_alias needs to see them.
ConflictingSpellings = """
SELECT public.fpi_canonical_state(p.state) AS state, p.mandi,
       m.market_name AS market_alias_name,
       public.fpi_canonical_location('market',
                                     public.fpi_canonical_state(p.state),
                                     p.mandi) AS stored_name,
       count(*)
FROM public.mandi_prices p
JOIN market_intel.market_alias a
       ON a.state_name = public.fpi_canonical_state(p.state) AND a.raw_name = p.mandi
JOIN market_intel.market_master m ON m.market_id = a.market_id
WHERE p.arrival_date = %(arrival_date)s
  AND p.arrival_date IS NOT NULL
  AND p.modal_price > 0
  AND m.market_name IS DISTINCT FROM
      public.fpi_canonical_location('market',
                                    public.fpi_canonical_state(p.state),
                                    p.mandi)
GROUP BY 1, 2, m.market_name, 4
ORDER BY count(*) DESC, p.mandi
"""

# One log line per unresolved spelling is what makes the gap fixable, but a day
# can carry hundreds of them (67 of 1,616 spellings on 2026-12-14); past this
# many the rest are reported as a count so the daily log stays readable.
UNRESOLVED_LOG_LIMIT = 25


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


def unresolved_spellings(conn: psycopg.Connection, day: dt.date) -> list[tuple[str, str, int]]:
    """Feed market spellings for one day that no identity map knows.

    Each row is (state, raw market name, landing rows carrying it). Neither
    market_intel.market_alias nor public.location_alias can name the market, so
    the write path refuses those rows rather than store the raw spelling as a
    market of its own. This is the list an operator works through when a series
    looks short: add the alias, replay the day.
    """
    with conn.cursor() as cur:
        cur.execute(UnresolvedSpellings, {"arrival_date": day})
        return cur.fetchall()


def conflicting_spellings(conn: psycopg.Connection, day: dt.date) -> list[tuple]:
    """Spellings both identity maps know but file under different names.

    Each row is (state, raw market name, market_alias name, name the store
    holds, landing rows). The store keeps its own answer, so these are not a
    write error: they are the two maps disagreeing about one market.
    """
    with conn.cursor() as cur:
        cur.execute(ConflictingSpellings, {"arrival_date": day})
        return cur.fetchall()


def _report_unresolved(conn: psycopg.Connection, days: list[dt.date]) -> int:
    """Log every unresolved spelling; return how many landing rows were refused."""
    refused = 0
    for day in days:
        spellings = unresolved_spellings(conn, day)
        if not spellings:
            continue
        refused += sum(n for _, _, n in spellings)
        log.warning(
            "%s: %d market spelling(s) that no identity map knows, %d landing "
            "row(s) refused from the canonical store",
            day, len(spellings), sum(n for _, _, n in spellings),
        )
        for state, raw, n in spellings[:UNRESOLVED_LOG_LIMIT]:
            log.warning("  unresolved: %s | %s | %d row(s)", state, raw, n)
        if len(spellings) > UNRESOLVED_LOG_LIMIT:
            log.warning(
                "  ... and %d more spelling(s); see unresolved_spellings(conn, %r)",
                len(spellings) - UNRESOLVED_LOG_LIMIT, day,
            )
    for day in days:
        conflicts = conflicting_spellings(conn, day)
        if not conflicts:
            continue
        log.warning(
            "%s: %d market spelling(s) the two identity maps name differently",
            day, len(conflicts),
        )
        for state, raw, alias_name, stored, n in conflicts[:UNRESOLVED_LOG_LIMIT]:
            log.warning("  name conflict: %s | %s | market_alias=%r stored=%r | %d row(s)",
                        state, raw, alias_name, stored, n)
        if len(conflicts) > UNRESOLVED_LOG_LIMIT:
            log.warning(
                "  ... and %d more conflict(s); see conflicting_spellings(conn, %r)",
                len(conflicts) - UNRESOLVED_LOG_LIMIT, day,
            )
    return refused


def upsert_rows(conn: psycopg.Connection, rows: list[dict]) -> int:
    """Land the feed's rows, then bring the canonical store in line with them.

    Three steps per arrival date, in this order:

    1. log the landing rows whose business key the store already holds
       (``_ARCHIVE_EXISTING``) — refused rows are never silently dropped;
    2. insert the rows the store is missing, resolved to canonical market
       identity, logging within-batch duplicates (``CanonicalUpsert``);
    3. report the spellings no identity map knows (those rows were refused, not
       stored raw, so the alias layer is what has to grow) and the spellings the
       two maps name differently.
    """
    if not rows:
        return 0
    _touch_commodities(conn, rows, max(r["arrival_date"] for r in rows))
    days = sorted({r["arrival_date"] for r in rows})
    with conn.cursor() as cur:
        cur.executemany(UPsert, rows)
        for day in days:
            params = {"arrival_date": day, "source_file": f"data.gov.in.{day}"}
            cur.execute(_ARCHIVE_EXISTING, params)
            cur.execute(CanonicalUpsert, params)
            inserted, dropped = cur.fetchone()
            log.info("%s: %d row(s) promoted, %d within-batch duplicate(s) logged",
                     day, inserted, dropped)
    _report_unresolved(conn, days)
    return len(rows)


def fetch_page(client: httpx.Client, api_key: str, offset: int, limit: int) -> list[dict]:
    url = f"{config.DATA_GOV_BASE}"
    params = {"api-key": api_key, "limit": limit, "offset": offset, "format": "json"}
    last_error: str | None = None
    for attempt in range(config.MAX_RETRIES):
        wait = config.BACKOFF_BASE_SECONDS * (2**attempt)
        more = attempt + 1 < config.MAX_RETRIES

        def _pause(reason: str) -> None:
            log.warning("%s at offset %s; %s", reason, offset,
                        f"retrying in {wait}s" if more else "out of retries")
            if more:
                time.sleep(wait)

        try:
            resp = client.get(url, params=params, timeout=40)
        except httpx.TransportError as e:
            # TransportError covers DNS resolution failures (ConnectError),
            # connect/read timeouts and dropped connections. A transient read
            # timeout used to abort the whole unattended daily run (2026-12-05).
            last_error = f"{type(e).__name__}: {e}"
            _pause(f"transport error ({last_error})")
            continue
        if resp.status_code == 429 or resp.status_code >= 500:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                wait = max(wait, int(retry_after))
            last_error = f"HTTP {resp.status_code}"
            _pause(last_error)
            continue
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError as e:
            # A truncated body (the feed writing its daily snapshot) is
            # transient, so it backs off like a timeout instead of aborting.
            last_error = f"invalid JSON: {e}"
            _pause(last_error)
            continue
        if "error" in data:
            raise RuntimeError(f"data.gov.in error: {data['error']}")
        return data.get("records", [])
    raise RuntimeError(
        f"fetch failed after {config.MAX_RETRIES} retries at offset {offset}: "
        f"{last_error or 'unknown error'}")


def record_run(
    conn: psycopg.Connection,
    *,
    status: str,
    started_at: dt.datetime,
    date_from: dt.date | None = None,
    date_to: dt.date | None = None,
    rows_fetched: int = 0,
    rows_inserted: int = 0,
    error_message: str | None = None,
) -> int:
    """Append one row to market_intel.daily_import_log.

    /admin/health derives `last_successful_ingestion` from status='ok' rows
    only, so a 'partial' run is recorded with its failed states but never
    claims the data is fresh.
    """
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO market_intel.daily_import_log
                   (started_at, finished_at, date_from, date_to, rows_fetched,
                    rows_inserted, status, error_message)
               VALUES (%s, now(), %s, %s, %s, %s, %s, %s)
               RETURNING run_id""",
            (started_at, date_from, date_to, rows_fetched, rows_inserted,
             status, error_message),
        )
        return cur.fetchone()[0]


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
    started = dt.datetime.now(dt.timezone.utc)
    states_seen: set[str] = set()
    days_seen: set[dt.date] = set()
    with httpx.Client(headers=headers) as client:
        while max_pages is None or pages < max_pages:
            try:
                records = fetch_page(client, api_key, offset, page_size)
            except RuntimeError as e:
                # Retries are exhausted: keep the pages already stored, record
                # the run as 'partial' with the states that never arrived, and
                # let the caller resume from its checkpoint (next_offset).
                failed = [s for s in config.INGEST_STATES if s not in states_seen]
                try:
                    record_run(
                        conn,
                        status="partial",
                        started_at=started,
                        date_from=min(days_seen) if days_seen else None,
                        date_to=max(days_seen) if days_seen else None,
                        rows_fetched=fetched,
                        rows_inserted=stored,
                        error_message=json.dumps({
                            "reason": str(e),
                            "failed_states": failed,
                            "pages_done": pages,
                            "resume_offset": offset,
                        }),
                    )
                except Exception:
                    log.exception("could not record the partial import run")
                raise
            if not records:
                break
            fetched += len(records)
            rows = [r for r in (normalize(rec) for rec in records) if r]
            stored += upsert_rows(conn, rows)
            states_seen.update(r["state"] for r in rows)
            days_seen.update(r["arrival_date"] for r in rows)
            pages += 1
            offset += len(records)
            log.info("page %s: offset now %s (%s fetched, %s stored)", pages, offset, fetched, stored)
            time.sleep(config.PAGE_PAUSE_SECONDS)
    return {
        "pages": pages,
        "fetched": fetched,
        "stored_for_states": stored,
        "next_offset": offset,
        "status": "ok",
        "states": sorted(states_seen),
        "states_missing": [s for s in config.INGEST_STATES if s not in states_seen],
    }
