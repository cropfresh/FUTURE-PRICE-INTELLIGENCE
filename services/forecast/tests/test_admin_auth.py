"""Admin token-auth tests for the mutating /admin/* endpoints.

Runs against the real app with a stubbed DB connection — no database is
touched. The token under test is a test-only value set in-process; it is
never a real secret.
"""

import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fastapi.testclient import TestClient  # noqa: E402

from app import config, main  # noqa: E402

TEST_TOKEN = "test-admin-token-not-a-real-secret"
ADMIN_HEADERS = {"X-Admin-Token": TEST_TOKEN}


class _FakeCursor:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        pass

    def fetchall(self):
        return []


class _FakeConn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return _FakeCursor()

    def close(self):
        pass


class AdminAuthTests(unittest.TestCase):
    def setUp(self):
        config_patch = mock.patch.object(config, "ADMIN_API_TOKEN", TEST_TOKEN)
        conn_patch = mock.patch.object(main, "_conn", lambda: _FakeConn())
        config_patch.start()
        conn_patch.start()
        self.addCleanup(config_patch.stop)
        self.addCleanup(conn_patch.stop)
        self.client = TestClient(main.app, raise_server_exceptions=False)

    def test_missing_token_is_401(self):
        for path in (
            "/admin/ingest/mandi",
            "/admin/ingest/ncdex",
            "/admin/forecast/run",
        ):
            res = self.client.post(path)
            self.assertEqual(res.status_code, 401, path)
            self.assertNotIn(TEST_TOKEN, res.text)

    def test_invalid_token_is_401(self):
        res = self.client.post("/admin/forecast/run", headers={"X-Admin-Token": "wrong-token"})
        self.assertEqual(res.status_code, 401)
        self.assertNotIn(TEST_TOKEN, res.text)

    def test_valid_token_allows_admin_endpoint(self):
        run_daily = mock.MagicMock(return_value={"ok": True})
        with mock.patch.object(main.engine, "run_daily", run_daily):
            res = self.client.post("/admin/forecast/run", headers=ADMIN_HEADERS)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"ok": True})
        run_daily.assert_called_once()

    def test_admin_endpoints_all_require_token(self):
        from app import amic

        bulletin = {"content": b"pdf", "filename": "b.pdf", "content_type": "application/pdf"}
        res = self.client.post(
            "/admin/amic/bulletin",
            params={"published_period": "Kharif 2026", "crops_covered": "Tomato"},
            files=bulletin,
        )
        self.assertEqual(res.status_code, 401)
        res = self.client.post(
            "/admin/amic/forecast",
            json={"bulletin_id": 1, "commodity": "Tomato", "mandi": "Kolar", "forecasts": []},
        )
        self.assertEqual(res.status_code, 401)

    def test_public_endpoints_stay_open(self):
        res = self.client.get(
            "/api/v1/prices/history",
            params={"commodity": "Tomato", "mandi": "Kolar", "from": "2026-01-01", "to": "2026-01-31"},
        )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["series"], [])

    def test_unconfigured_token_fails_closed(self):
        with mock.patch.object(config, "ADMIN_API_TOKEN", ""):
            res = self.client.post("/admin/forecast/run", headers=ADMIN_HEADERS)
        self.assertEqual(res.status_code, 503)


if __name__ == "__main__":
    unittest.main()
