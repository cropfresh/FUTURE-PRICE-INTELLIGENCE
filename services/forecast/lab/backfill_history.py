"""Backfill market_intel.mandi_prices from the data.gov.in history resource.

Why this exists: the current daily-price resource (`config.DATA_GOV_BASE`) is a
one-day snapshot that is rewritten each morning, so any day the nightly job
misses is gone from that feed for good. The same Agmarknet history is published
as its own data.gov.in resource with server-side `State` / `Commodity` /
`Arrival_Date` filters, which is what this script reads.

Reads one Arrival_Date at a time, writes the raw landing table
`public.mandi_prices` and promotes once per day into `market_intel.mandi_prices`
with the same idempotent SQL the nightly ingest uses. Promotion runs once per
day because a measured day is ~86% network, ~6% landing upsert and ~8%
promotion, so promoting per page would only add work.

Safety model:
- Dry run is the default: nothing is written unless `--apply` is passed.
- Resumable: a day whose last logged ratio is at or above `--threshold`
  (default 0.98) is skipped, so an interrupted run continues where it stopped.
- One JSON-lines record per day on `--log`, including dry runs and errors.
- Three consecutive errors abort the run instead of grinding the whole range.
- HTTP 429 is honoured through Retry-After; transport errors retry with
  exponential backoff; the API key is redacted from every message emitted.

Usage:
    python -m lab.backfill_history --from 2026-05-01 --to 2026-05-03
    python -m lab.backfill_history --from 2026-05-01 --to 2026-10-31 --apply
    python -m lab.backfill_history --from 2026-05-01 --to 2026-05-01 --apply --force

Not scheduled anywhere: it is a manual, re-runnable tool.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config, db  # noqa: E402
from app.ingestion.datagov import (  # noqa: E402
    CanonicalUpsert,
    UPsert,
    _ARCHIVE_EXISTING,
    canonical_commodity,
    canonical_state,
    parse_arrival_date,
)

log = logging.getLogger("backfill_history")

HISTORY_RESOURCE = "35985678-0d79-46b4-9ed6-6f13308a1d24"
HISTORY_URL = f"https://api.data.gov.in/resource/{HISTORY_RESOURCE}"
USER_AGENT = "curl/8.5.0"  # data.gov.in resets long walks on httpx's default UA
PAGE = 1000
PAGE_SLEEP = 1.0  # at most one request per second
SKIP_RATIO = 0.98
MAX_CONSECUTIVE_ERRORS = 3
MAX_429_WAIT = 120
RETRIES = 3
KEY_FIELDS = ("State", "District", "Market", "Commodity", "Variety", "Grade")

HISTORY_FIELDS = {
    "state": "State",
    "district": "District",
    "market": "Market",
    "commodity": "Commodity",
    "variety": "Variety",
    "grade": "Grade",
    "arrival_date": "Arrival_Date",
    "min_price": "Min_Price",
    "max_price": "Max_Price",
    "modal_price": "Modal_Price",
}


class FetchError(RuntimeError):
    """Network or payload failure for one day, already key-redacted."""


def redact(text: str, secret: str) -> str:
    """Strip any copy of the API key from a message before it is logged."""
    out = str(text)
    if secret:
        out = out.replace(secret, "***")
    return out


def _num(raw):
    if raw is None:
        return None
    raw = str(raw).strip()
    return raw or None


def to_landing_row(rec: dict) -> dict | None:
    """Map one history record onto the public.mandi_prices landing shape."""
    try:
        return {
            "commodity": canonical_commodity(rec[HISTORY_FIELDS["commodity"]].strip()),
            "mandi": rec[HISTORY_FIELDS["market"]].strip(),
            "state": canonical_state(rec[HISTORY_FIELDS["state"]].strip()),
            "district": (rec.get(HISTORY_FIELDS["district"]) or "").strip() or None,
            "variety": (rec.get(HISTORY_FIELDS["variety"]) or "").strip() or None,
            "grade": (rec.get(HISTORY_FIELDS["grade"]) or "").strip() or None,
            "arrival_date": parse_arrival_date(rec[HISTORY_FIELDS["arrival_date"]]),
            "min_price": _num(rec.get(HISTORY_FIELDS["min_price"])),
            "max_price": _num(rec.get(HISTORY_FIELDS["max_price"])),
            "modal_price": _num(rec.get(HISTORY_FIELDS["modal_price"])),
        }
    except (KeyError, ValueError, AttributeError) as e:
        log.warning("skipping malformed history record: %s", e)
        return None


def distinct_keys(records: list[dict]) -> int:
    """Business keys exactly as the feed spells them."""
    return len({tuple((r.get(k) or "").strip() for k in KEY_FIELDS) for r in records})


def _retry_after(resp: httpx.Response) -> int:
    raw = resp.headers.get("Retry-After", "")
    try:
        return max(1, min(MAX_429_WAIT, int(str(raw).strip())))
    except (TypeError, ValueError):
        return 10


def _get(client: httpx.Client, params: dict, api_key: str) -> dict:
    """One GET with 429 handling, transport retries and key redaction."""
    last: Exception | None = None
    for attempt in range(RETRIES + 1):
        try:
            resp = client.get(HISTORY_URL, params=params)
        except httpx.HTTPError as e:
            last = e
        else:
            if resp.status_code == 429:
                wait = _retry_after(resp)
                log.warning("429 from upstream, waiting %ss", wait)
                time.sleep(wait)
                continue
            if resp.status_code >= 500:
                last = FetchError(f"HTTP {resp.status_code}")
            else:
                resp.raise_for_status()
                try:
                    return resp.json()
                except ValueError as e:
                    last = FetchError(f"truncated JSON: {e}")
        if attempt < RETRIES:
            backoff = 2 ** attempt
            log.warning("upstream %s, retrying in %ss", type(last).__name__, backoff)
            time.sleep(backoff)
    raise FetchError(redact(f"{type(last).__name__}: {last}", api_key))


def fetch_day(client: httpx.Client, api_key: str, day: dt.date,
              states: list[str] | None = None,
              commodities: list[str] | None = None) -> tuple[int, list[dict]]:
    """Return (upstream_total, records) for one Arrival_Date."""
    date_param = day.strftime("%d/%m/%Y")
    records: list[dict] = []
    total = 0
    offset = 0
    first = True
    while True:
        params = {
            "api-key": api_key,
            "format": "json",
            "limit": PAGE,
            "offset": offset,
            "filters[Arrival_Date]": date_param,
        }
        if states and len(states) == 1:
            params["filters[State]"] = states[0]
        if commodities and len(commodities) == 1:
            params["filters[Commodity]"] = commodities[0]
        if not first:
            time.sleep(PAGE_SLEEP)  # at most one request per second
        first = False
        payload = _get(client, params, api_key)
        total = int(payload.get("total") or 0)
        page = payload.get("records") or []
        records.extend(page)
        offset += len(page)
        if not page or offset >= total:
            break
    return total, records


def read_log(path: Path) -> dict[str, float]:
    """date -> best ratio already logged (0.0 for error-only records)."""
    done: dict[str, float] = {}
    if not path.exists():
        return done
    for line in path.read_text().splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        day = rec.get("date")
        if not day:
            continue
        done[day] = max(done.get(day, 0.0), float(rec.get("ratio") or 0.0))
    return done


def stored_rows(conn, day: dt.date) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM market_intel.mandi_prices WHERE arrival_date = %s", (day,))
        return cur.fetchone()[0]


def landing_rows(conn, day: dt.date) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.mandi_prices WHERE arrival_date = %s", (day,))
        return cur.fetchone()[0]


def backfill_day(conn, client, api_key, day, args, apply: bool) -> dict:
    """Fetch one day and, when applying, land + promote it. Returns the log record."""
    t0 = time.time()
    landing_before = landing_rows(conn, day) if apply else None
    upstream, records = fetch_day(client, api_key, day, args.state, args.commodity)
    fetch_secs = round(time.time() - t0, 1)

    rows = [r for r in (to_landing_row(rec) for rec in records) if r]
    if args.state:
        wanted = {canonical_state(s) for s in args.state}
        rows = [r for r in rows if r["state"] in wanted]
    if args.commodity:
        wanted = {canonical_commodity(c) for c in args.commodity}
        rows = [r for r in rows if r["commodity"] in wanted]

    rec = {
        "date": str(day),
        "upstream": upstream,
        "fetched": len(records),
        "upstream_keys": distinct_keys(records),
        "rows": len(rows),
        "fetch_secs": fetch_secs,
        "applied": apply,
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    if not apply:
        rec["stored"] = stored_rows(conn, day)
        rec["landing"] = landing_rows(conn, day)
        rec["promoted"] = 0
        rec["ratio"] = round(rec["stored"] / upstream, 4) if upstream else None
        rec["status"] = "dry-run"
        return rec

    t1 = time.time()
    promoted = 0
    archived = 0
    if rows:
        with conn.cursor() as cur:
            cur.executemany(UPsert, rows)
        with conn.cursor() as cur:
            params = {
                "arrival_date": day,
                "source_file": f"data.gov.in:history:{day}",
            }
            # same contract as the daily path (upsert_rows): rows whose business
            # key the store already holds are logged, not silently dropped, and
            # identical copies leave the landing table so the upsert sees only
            # genuinely new keys
            cur.execute(_ARCHIVE_EXISTING, params)
            archived = cur.rowcount
            cur.execute(CanonicalUpsert, params)
            # CanonicalUpsert ends with a counts SELECT (inserted, logged); the
            # statement's own rowcount is 1 regardless of what it wrote.
            promoted = cur.fetchone()[0]
    stored = stored_rows(conn, day)
    rec.update({
        "landing_before": landing_before,
        "landing": landing_rows(conn, day),
        "stored": stored,
        "promoted": promoted,
        "archived": archived,
        "write_secs": round(time.time() - t1, 1),
        "ratio": round(stored / upstream, 4) if upstream else None,
        "status": "applied",
    })
    return rec


def _append_jsonl(path: Path, rec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


def _fmt(rec: dict, dry: bool) -> str:
    ratio = rec.get("ratio")
    tail = f"ratio={ratio}" if ratio is not None else "ratio=n/a"
    if dry:
        return (f"{rec['date']} upstream={rec['upstream']:6d} fetched={rec['fetched']:6d} "
                f"stored={rec['stored']:6d} {tail} {rec['fetch_secs']}s dry-run")
    return (f"{rec['date']} upstream={rec['upstream']:6d} fetched={rec['fetched']:6d} "
            f"landing={rec['landing']:6d} promoted={rec['promoted']:6d} "
            f"stored={rec['stored']:6d} {tail} {rec['fetch_secs']}s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="date_from", required=True, type=dt.date.fromisoformat)
    ap.add_argument("--to", dest="date_to", required=True, type=dt.date.fromisoformat)
    ap.add_argument("--commodity", action="append", help="restrict to a commodity (repeatable)")
    ap.add_argument("--state", action="append", help="restrict to a state (one state only)")
    ap.add_argument("--apply", action="store_true", help="actually write (default: dry run)")
    ap.add_argument("--dry-run", action="store_true", help="accepted for symmetry; this is the default")
    ap.add_argument("--log", type=Path, default=Path("logs/backfill_history.jsonl"),
                    help="append one JSON line per day here")
    ap.add_argument("--threshold", type=float, default=SKIP_RATIO,
                    help=f"skip days whose logged ratio is at least this (default {SKIP_RATIO})")
    ap.add_argument("--force", action="store_true", help="re-fetch days already at the threshold")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # httpx logs every request URL, and the URL carries api-key: keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    apply = bool(args.apply) and not args.dry_run

    api_key = config.DATA_GOV_API_KEY
    if not api_key:
        log.error("DATA_GOV_API_KEY is not set")
        return 2
    if args.date_to < args.date_from:
        log.error("--to is before --from")
        return 2

    done = read_log(args.log)
    conn = db.connect()
    day = args.date_from
    totals = {"days": 0, "skipped": 0, "applied": 0, "upstream": 0, "fetched": 0,
              "landing": 0, "promoted": 0, "errors": 0}
    consecutive_errors = 0

    log.info("range %s..%s apply=%s threshold=%.2f log=%s",
             args.date_from, args.date_to, apply, args.threshold, args.log)
    with httpx.Client(headers={"User-Agent": USER_AGENT},
                      timeout=httpx.Timeout(120, connect=20)) as client:
        while day <= args.date_to:
            key = str(day)
            if not args.force and done.get(key, 0.0) >= args.threshold:
                totals["skipped"] += 1
                log.info("%s already at ratio %.4f, skipped", key, done[key])
                day += dt.timedelta(days=1)
                continue
            try:
                rec = backfill_day(conn, client, api_key, day, args, apply)
            except Exception as e:  # one bad day must not end the run
                consecutive_errors += 1
                totals["errors"] += 1
                message = redact(f"{type(e).__name__}: {e}", api_key)
                _append_jsonl(args.log, {
                    "date": key, "status": "error", "error": message, "applied": apply,
                    "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                })
                log.error("%s failed: %s", key, message)
                if consecutive_errors >= MAX_CONSECUTIVE_ERRORS:
                    log.error("%d consecutive errors, stopping", consecutive_errors)
                    conn.close()
                    return 3
                day += dt.timedelta(days=1)
                continue
            consecutive_errors = 0
            _append_jsonl(args.log, rec)
            totals["days"] += 1
            totals["upstream"] += rec["upstream"]
            totals["fetched"] += rec["fetched"]
            totals["landing"] += rec.get("landing", 0)
            totals["promoted"] += rec.get("promoted", 0)
            if rec.get("status") == "applied":
                totals["applied"] += 1
            print(_fmt(rec, not apply), flush=True)
            day += dt.timedelta(days=1)

    conn.close()
    print(f"\ndays={totals['days']} skipped={totals['skipped']} applied={totals['applied']} "
          f"errors={totals['errors']} upstream={totals['upstream']} fetched={totals['fetched']} "
          f"landing={totals['landing']} promoted={totals['promoted']} dry_run={not apply}")
    print(f"log: {args.log}")
    return 0 if totals["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
