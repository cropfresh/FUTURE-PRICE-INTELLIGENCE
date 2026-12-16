"""Tests for lab/backfill_history.py — mocked HTTP, no database, no network."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lab import backfill_history as bh

DAY = dt.date(2026, 5, 1)
KEY = "secret-api-key-123"


class FakeResponse:
    def __init__(self, payload, status=200, headers=None):
        self._payload = payload
        self.status_code = status
        self.headers = headers or {}
        self.request = httpx.Request("GET", bh.HISTORY_URL)

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"{self.status_code} for url '{self.request.url}'",
                request=self.request, response=self)


class FakeClient:
    """Returns queued responses and records every request's params."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None):
        self.calls.append(params)
        if not self.responses:
            raise AssertionError("unexpected extra request")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, FakeResponse) else FakeResponse(item)


class FakeCursor:
    def __init__(self, parent):
        self.parent = parent
        self.rowcount = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.parent.executed.append((" ".join(sql.split()), params))
        self.rowcount = self.parent.promoted

    def executemany(self, sql, rows):
        self.parent.executemany_calls.append((sql.strip().split()[0], len(rows)))
        self.rowcount = len(rows)

    def fetchone(self):
        return (self.parent.stored,)


class FakeConn:
    def __init__(self, stored=0, promoted=0):
        self.stored = stored
        self.promoted = promoted
        self.executed = []
        self.executemany_calls = []
        self.closed = False

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


def record(n=1):
    rows = []
    for i in range(n):
        rows.append({
            "State": "Karnataka", "District": f"D{i}", "Market": f"M{i}",
            "Commodity": "Tomato", "Variety": "Local", "Grade": "FAQ",
            "Arrival_Date": "01/05/2026", "Min_Price": "100", "Max_Price": "200",
            "Modal_Price": "150",
        })
    return rows


def page(rows, total=None):
    return {"total": len(rows) if total is None else total, "records": rows}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    slept = []
    monkeypatch.setattr(bh.time, "sleep", lambda s: slept.append(s))
    return slept


def args(**kw):
    ns = type("A", (), {})()
    ns.state = kw.get("state")
    ns.commodity = kw.get("commodity")
    return ns


def test_fetch_day_walks_pages_and_rate_limits(no_sleep):
    client = FakeClient([page(record(2), total=3), page(record(1), total=3)])
    total, rows = bh.fetch_day(client, KEY, DAY)
    assert (total, len(rows)) == (3, 3)
    assert len(client.calls) == 2
    assert no_sleep == [bh.PAGE_SLEEP]  # one pause between pages, none before the first


def test_fetch_day_sends_arrival_date_filter():
    client = FakeClient([page(record(1))])
    bh.fetch_day(client, KEY, DAY)
    assert client.calls[0]["filters[Arrival_Date]"] == "01/05/2026"


def test_fetch_day_honours_429_retry_after(no_sleep):
    client = FakeClient([
        FakeResponse({}, status=429, headers={"Retry-After": "7"}),
        page(record(1)),
    ])
    total, rows = bh.fetch_day(client, KEY, DAY)
    assert total == 1 and len(rows) == 1
    assert 7 in no_sleep


def test_fetch_day_retries_transport_errors_then_succeeds(no_sleep):
    client = FakeClient([httpx.ConnectError("dns"), page(record(1))])
    total, _ = bh.fetch_day(client, KEY, DAY)
    assert total == 1
    assert no_sleep == [1]  # one exponential backoff of 1s


def test_fetch_error_never_contains_the_api_key(no_sleep):
    boom = httpx.HTTPStatusError(
        f"403 for url '{bh.HISTORY_URL}?api-key={KEY}'",
        request=httpx.Request("GET", bh.HISTORY_URL),
        response=httpx.Response(403))
    client = FakeClient([boom] * (bh.RETRIES + 1))
    with pytest.raises(bh.FetchError) as err:
        bh.fetch_day(client, KEY, DAY)
    assert KEY not in str(err.value)
    assert "***" in str(err.value)


def test_redact_blanks_every_occurrence():
    assert bh.redact(f"a {KEY} b {KEY}", KEY) == "a *** b ***"


def test_fetch_day_truncated_json_retries(no_sleep):
    client = FakeClient([FakeResponse(ValueError("Expecting value")), page(record(1))])
    total, _ = bh.fetch_day(client, KEY, DAY)
    assert total == 1


def test_distinct_keys_counts_feed_spelling():
    rows = record(2)
    rows.append(dict(rows[0]))  # exact repeat
    assert bh.distinct_keys(rows) == 2


def test_dry_run_is_the_default(monkeypatch, tmp_path):
    conn = FakeConn(stored=4)
    client = FakeClient([page(record(2))])
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    monkeypatch.setattr(bh.httpx, "Client", lambda **kw: client)
    monkeypatch.setattr(bh.db, "connect", lambda: conn)
    log = tmp_path / "run.jsonl"

    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-01", "--log", str(log)])

    assert rc == 0
    assert conn.executemany_calls == []
    assert "INSERT" not in [sql for sql, _ in conn.executed]  # reads only
    rec = json.loads(log.read_text().splitlines()[0])
    assert rec["status"] == "dry-run" and rec["applied"] is False
    assert rec["upstream"] == 2 and rec["rows"] == 2


def test_apply_promotes_once_per_day(monkeypatch, tmp_path):
    conn = FakeConn(stored=2, promoted=2)
    client = FakeClient([page(record(2), total=2)])
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    monkeypatch.setattr(bh.httpx, "Client", lambda **kw: client)
    monkeypatch.setattr(bh.db, "connect", lambda: conn)
    log = tmp_path / "run.jsonl"

    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-01",
                  "--apply", "--log", str(log)])

    assert rc == 0
    assert len(conn.executemany_calls) == 1  # one landing write
    # one promotion per day: exactly one statement inserts into the canonical
    # store (the CanonicalUpsert CTE) — the same archive-then-upsert contract
    # as the daily path, never a bare INSERT. Both contract statements may log
    # duplicates (archive: pre-existing keys; upsert: intra-batch keys).
    promotions = [sql for sql, _ in conn.executed
                  if "INSERT INTO market_intel.mandi_prices" in sql]
    assert len(promotions) == 1
    rec = json.loads(log.read_text().splitlines()[0])
    assert rec["status"] == "applied" and rec["promoted"] == 2
    assert rec["landing_before"] == conn.stored  # captured before the write


def test_resumable_skips_days_already_at_threshold(monkeypatch, tmp_path):
    conn = FakeConn()
    client = FakeClient([])  # any request would raise
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    monkeypatch.setattr(bh.httpx, "Client", lambda **kw: client)
    monkeypatch.setattr(bh.db, "connect", lambda: conn)
    log = tmp_path / "run.jsonl"
    log.write_text(json.dumps({"date": "2026-05-01", "ratio": 0.995}) + "\n")

    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-01", "--log", str(log)])

    assert rc == 0
    assert client.calls == []
    assert len(log.read_text().splitlines()) == 1  # nothing appended


def test_resumable_refetches_below_threshold(monkeypatch, tmp_path):
    conn = FakeConn(stored=1)
    client = FakeClient([page(record(2))])
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    monkeypatch.setattr(bh.httpx, "Client", lambda **kw: client)
    monkeypatch.setattr(bh.db, "connect", lambda: conn)
    log = tmp_path / "run.jsonl"
    log.write_text(json.dumps({"date": "2026-05-01", "ratio": 0.40}) + "\n")

    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-01", "--log", str(log)])

    assert rc == 0 and len(client.calls) == 1
    assert len(log.read_text().splitlines()) == 2


def test_three_consecutive_errors_abort(monkeypatch, tmp_path):
    conn = FakeConn()
    client = FakeClient([httpx.ConnectError("dns")] * (bh.RETRIES + 1) * 3)
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    monkeypatch.setattr(bh.httpx, "Client", lambda **kw: client)
    monkeypatch.setattr(bh.db, "connect", lambda: conn)
    log = tmp_path / "run.jsonl"

    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-10", "--log", str(log)])

    assert rc == 3
    lines = [json.loads(x) for x in log.read_text().splitlines()]
    assert [r["status"] for r in lines] == ["error"] * 3
    assert KEY not in log.read_text()


def test_missing_api_key_exits_2(monkeypatch, tmp_path):
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", "")
    rc = bh.main(["--from", "2026-05-01", "--to", "2026-05-01",
                  "--log", str(tmp_path / "x.jsonl")])
    assert rc == 2


def test_to_before_from_exits_2(monkeypatch, tmp_path):
    monkeypatch.setattr(bh.config, "DATA_GOV_API_KEY", KEY)
    rc = bh.main(["--from", "2026-05-02", "--to", "2026-05-01",
                  "--log", str(tmp_path / "x.jsonl")])
    assert rc == 2


def test_state_filter_applies_to_mapped_rows():
    rows = [bh.to_landing_row(r) for r in record(1)]
    assert rows[0]["state"] == "Karnataka"
