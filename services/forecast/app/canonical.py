"""Canonical-only reads (REQ-10, story 1.4).

Farmer-facing connections must never resolve `mandi_prices` to the legacy
`public.mandi_prices` table. Under the default search_path ("$user", public)
a bare reference does exactly that, so CanonicalCursor scans every statement
and refuses any `mandi_prices` reference that is not qualified by
`market_intel.` before it reaches the server: the read fails rather than
serves legacy rows.
"""
from __future__ import annotations

import re

import psycopg
from psycopg import sql

# Statement text is scanned case-insensitively; every occurrence of the
# mandi_prices token must be preceded by the market_intel. qualifier
# (whitespace between qualifier and dot is accepted).
_TOKEN = re.compile(r"\bmandi_prices\b", re.IGNORECASE)
_QUALIFIED = re.compile(r"(?i)\bmarket_intel\s*\.\s*$")


class LegacyReadRefused(RuntimeError):
    """A statement would have resolved mandi_prices to the legacy table."""


def assert_canonical(statement: str) -> str:
    """Return the statement unchanged, or raise LegacyReadRefused."""
    for match in _TOKEN.finditer(statement):
        prefix = statement[: match.start()].rstrip()
        if not _QUALIFIED.search(prefix):
            raise LegacyReadRefused(
                "LEGACY_READ_REFUSED: mandi_prices must be read as "
                "market_intel.mandi_prices on this connection"
            )
    return statement


class CanonicalCursor(psycopg.Cursor):
    """Cursor that refuses statements pointing at the legacy price table."""

    def execute(self, query, params=None, *, prepare=None, binary=None):
        assert_canonical(_statement_text(query, self.connection))
        return super().execute(query, params, prepare=prepare, binary=binary)

    def executemany(self, query, params_seq, *, returning=False):
        assert_canonical(_statement_text(query, self.connection))
        return super().executemany(query, params_seq, returning=returning)


def _statement_text(query, conn) -> str:
    """The SQL text to scan: a plain string as-is, a composed query rendered."""
    if isinstance(query, str):
        return query
    if isinstance(query, sql.Composable):
        return query.as_string(conn)
    return str(query)
