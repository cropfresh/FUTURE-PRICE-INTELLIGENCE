"""Unit tests for the data.gov.in page fetch retry policy.

The daily job is unattended: one transient read timeout used to abort the
whole run (2026-12-05). Transport errors and 5xx now back off and retry like
429; a hard 4xx still fails immediately.
"""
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


if __name__ == "__main__":
    unittest.main()
