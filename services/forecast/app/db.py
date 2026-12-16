import psycopg

from app import config
from app.canonical import CanonicalCursor

_pool = None


def connect(*, canonical_only: bool = False) -> psycopg.Connection:
    """Open a connection; canonical_only refuses reads of the legacy table."""
    kwargs: dict = {}
    if canonical_only:
        kwargs["cursor_factory"] = CanonicalCursor
    return psycopg.connect(config.DATABASE_URL, autocommit=True, **kwargs)


def init_schema(conn: psycopg.Connection) -> None:
    """Apply db/init/001_schema.sql — used for local/manual setup (the Docker
    image applies it via docker-entrypoint-initdb.d)."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]  # services/forecast/app/db.py -> repo root
    sql = (root / "db" / "init" / "001_schema.sql").read_text()
    with conn.cursor() as cur:
        cur.execute(sql)
