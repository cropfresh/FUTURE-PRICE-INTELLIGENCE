"""CLI entry for ingestion jobs.

Usage:
    python -m app.ingestion.run backfill [--max-pages N]   # full history walk
    python -m app.ingestion.run daily                      # one daily pass
"""

import argparse
import logging

from app import config
from app.db import connect
from app.ingestion import datagov

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("job", choices=["backfill", "daily"])
    parser.add_argument("--max-pages", type=int, default=None)
    args = parser.parse_args()

    conn = connect()
    try:
        result = datagov.ingest(
            api_key=config.DATA_GOV_API_KEY,
            conn=conn,
            max_pages=args.max_pages if args.job == "backfill" else None,
        )
        print(result)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
