"""Unit tests for the data.gov.in page fetch retry policy.

The daily job is unattended: one transient read timeout used to abort the
whole run (2026-12-05). Transport errors and 5xx now back off and retry like
429; a hard 4xx still fails immediately.
"""
import json
import unittest
from unittest.mock import patch

import httpx

from app.ingestion import datagov


class FakeResponse:
    def __init__(self, status: int = 200, payload: dict | None = None,
                 headers: dict | None = None):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("GET", "https://example.test"),
                response=self,
            )

    def json(self) -> dict:
        return self._payload


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        item = self.outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@patch("app.ingestion.datagov.time.sleep", lambda *_: None)
class FetchPageRetryTests(unittest.TestCase):
    def setUp(self):
        self._max_retries = datagov.config.MAX_RETRIES
        datagov.config.MAX_RETRIES = 3

    def tearDown(self):
        datagov.config.MAX_RETRIES = self._max_retries

    def test_transport_error_is_retried(self):
        client = FakeClient([
            httpx.ReadTimeout("timed out"),
            FakeResponse(payload={"records": [{"commodity": "Onion"}]}),
        ])
        records = datagov.fetch_page(client, "key", 0, 100)
        self.assertEqual(records, [{"commodity": "Onion"}])
        self.assertEqual(client.calls, 2)

    def test_429_is_retried(self):
        client = FakeClient([
            FakeResponse(status=429, headers={"Retry-After": "1"}),
            FakeResponse(payload={"records": []}),
        ])
        self.assertEqual(datagov.fetch_page(client, "key", 0, 100), [])
        self.assertEqual(client.calls, 2)

    def test_5xx_is_retried(self):
        client = FakeClient([
            FakeResponse(status=503),
            FakeResponse(payload={"records": [{"commodity": "Ragi"}]}),
        ])
        self.assertEqual(datagov.fetch_page(client, "key", 0, 100),
                         [{"commodity": "Ragi"}])
        self.assertEqual(client.calls, 2)

    def test_exhausted_retries_raise_with_cause(self):
        client = FakeClient([httpx.ReadTimeout("timed out")] * 3)
        with self.assertRaises(RuntimeError) as ctx:
            datagov.fetch_page(client, "key", 0, 100)
        self.assertIn("after 3 retries", str(ctx.exception))
        self.assertIn("ReadTimeout", str(ctx.exception))
        self.assertEqual(client.calls, 3)

    def test_hard_4xx_fails_immediately(self):
        client = FakeClient([FakeResponse(status=400)])
        with self.assertRaises(httpx.HTTPStatusError):
            datagov.fetch_page(client, "key", 0, 100)
        self.assertEqual(client.calls, 1)

    def test_dns_connect_error_is_retried(self):
        # 2026-12-13: the nightly run died on "[Errno -3] Temporary failure in
        # name resolution" — a ConnectError, which is a TransportError.
        client = FakeClient([
            httpx.ConnectError("[Errno -3] Temporary failure in name resolution"),
            FakeResponse(payload={"records": []}),
        ])
        self.assertEqual(datagov.fetch_page(client, "key", 0, 100), [])
        self.assertEqual(client.calls, 2)

    def test_invalid_json_body_is_retried(self):
        class TruncatedBody(FakeResponse):
            def json(self):
                raise ValueError("Expecting value: line 1 column 1")

        client = FakeClient([
            TruncatedBody(),
            FakeResponse(payload={"records": [{"commodity": "Onion"}]}),
        ])
        self.assertEqual(datagov.fetch_page(client, "key", 0, 100),
                         [{"commodity": "Onion"}])
        self.assertEqual(client.calls, 2)


class _FakeHTTPClient:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@patch("app.ingestion.datagov.time.sleep", lambda *_: None)
class IngestPartialRunTests(unittest.TestCase):
    """A page that never arrives must leave a 'partial' run row naming the
    states that did not arrive, instead of aborting with no trace."""

    def setUp(self):
        self._states = datagov.config.INGEST_STATES
        datagov.config.INGEST_STATES = ["Karnataka", "Tamil Nadu"]
        self.recorded: dict = {}

    def tearDown(self):
        datagov.config.INGEST_STATES = self._states

    def _record(self, conn, **kwargs):
        self.recorded.update(kwargs)
        return 1

    def test_exhausted_page_records_partial_run_with_failed_states(self):
        page = [{
            "commodity": "Tomato", "market": "Binny Mill", "state": "Karnataka",
            "district": "Bengaluru", "arrival_date": "13/12/2026",
            "variety": "", "grade": "", "modal_price": "1200",
        }]
        calls = {"n": 0}

        def fake_fetch(client, key, offset, size):
            calls["n"] += 1
            if calls["n"] == 1:
                return page
            raise RuntimeError(
                "fetch failed after 5 retries at offset 1: ConnectError: DNS")

        with patch.object(datagov, "fetch_page", fake_fetch), \
                patch.object(datagov, "upsert_rows", lambda c, rows: len(rows)), \
                patch.object(datagov, "record_run", self._record), \
                patch.object(datagov.httpx, "Client", lambda **kw: _FakeHTTPClient()):
            with self.assertRaises(RuntimeError):
                datagov.ingest("key", object(), page_size=1)

        self.assertEqual(self.recorded["status"], "partial")
        self.assertEqual(self.recorded["rows_fetched"], 1)
        self.assertEqual(self.recorded["rows_inserted"], 1)
        payload = json.loads(self.recorded["error_message"])
        self.assertEqual(payload["failed_states"], ["Tamil Nadu"])
        self.assertEqual(payload["resume_offset"], 1)
        self.assertIn("ConnectError", payload["reason"])

    def test_clean_walk_reports_ok_and_no_missing_states(self):
        page = [{
            "commodity": "Onion", "market": "M", "state": "Karnataka",
            "district": "D", "arrival_date": "13/12/2026",
            "variety": "", "grade": "", "modal_price": "900",
        }]
        with patch.object(datagov, "fetch_page",
                          lambda *a: page if a[2] == 0 else []), \
                patch.object(datagov, "upsert_rows", lambda c, rows: len(rows)), \
                patch.object(datagov, "record_run", self._record), \
                patch.object(datagov.httpx, "Client", lambda **kw: _FakeHTTPClient()):
            res = datagov.ingest("key", object(), page_size=1)

        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["states_missing"], ["Tamil Nadu"])
        self.assertEqual(self.recorded, {})  # nothing written on success


class DailyJobCanonicalQueryTests(unittest.TestCase):
    """daily_job's top-commodity query read the legacy public.mandi_prices with
    legacy column names (commodity/mandi); it must read the canonical store."""

    def test_top_commodities_reads_canonical_columns(self):
        import importlib.util
        import sys
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "scripts" / "daily_job.py"
        sys.path.insert(0, str(path.parent))  # daily_job imports `backtest` top-level
        spec = importlib.util.spec_from_file_location("fpi_daily_job", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        from app.db import connect
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
            latest = cur.fetchone()[0]
            self.assertIsNotNone(latest, "canonical store is empty")
            cur.execute(
                "SELECT count(DISTINCT commodity_name) FROM market_intel.mandi_prices "
                "WHERE arrival_date = %s", (latest,))
            want = cur.fetchone()[0]

        got = mod.top_commodities(1000)
        self.assertGreater(len(got), 0)
        self.assertLessEqual(len(got), want)

    def test_run_wires_health_and_reconciliation_hooks(self):
        """The daily job is the only writer of the ops rows behind /admin/health;
        if a hook is dropped the payload silently stops updating (code review
        2026-12-15, finding F2). Pin the wiring by source."""
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "scripts" / "daily_job.py"
        src = path.read_text()
        for needle in (
            "record_field_population(conn)",
            "check_and_alert(conn)",
            "REFRESH MATERIALIZED VIEW CONCURRENTLY",
            "continuity_indicator(conn)",
            "reconcile.check_and_alert(conn)",
        ):
            self.assertIn(needle, src)



if __name__ == "__main__":
    unittest.main()
