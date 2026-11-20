"""Full-coverage backfill: walk the whole data.gov.in feed and upsert rows
for the configured states. Checkpoints the offset to resume after a stop."""
import logging
import os
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

# make `app` importable regardless of cwd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# .env's DATABASE_URL targets docker/localhost; on this dev box (no docker)
# force the embedded pgserver socket unless FPI_PGDATA says otherwise.
_dotenv = Path(__file__).resolve().parents[3] / ".env"
if _dotenv.exists():
    for _line in _dotenv.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

# .env's DATABASE_URL targets docker/localhost; on this dev box (no docker)
# force the embedded pgserver socket unless FPI_PGDATA says otherwise.
if os.environ.get("FPI_FORCE_LOCAL_PG", "1") == "1":
    os.environ["DATABASE_URL"] = "postgresql://postgres@/market_intel?host=" + os.environ.get("FPI_PGDATA", "/tmp/fpi-pgdata")
else:
    os.environ.setdefault("DATABASE_URL", "postgresql://postgres@/market_intel?host=/tmp/fpi-pgdata")
os.environ.setdefault("INGEST_STATES", "Karnataka,Andhra Pradesh,Tamil Nadu")

from app.db import connect, init_schema  # noqa: E402
from app.ingestion import datagov  # noqa: E402

conn = connect()
init_schema(conn)

offset = 0
checkpoint_path = Path(os.environ.get("FPI_CHECKPOINT", "/tmp/fpi_backfill_offset.txt"))
if checkpoint_path.exists():
    offset = int(checkpoint_path.read_text().strip() or 0)
    logging.info("resuming from offset %s", offset)

total = {"fetched": 0, "stored": 0}
pages = 0
MAX_PAGES = 3000  # hard cap; ~10 rec/page, ~11153 total

while pages < MAX_PAGES:
    try:
        res = datagov.ingest(
            api_key=os.environ["DATA_GOV_API_KEY"],
            conn=conn,
            start_offset=offset,
            max_pages=20,
        )
    except Exception as e:
        logging.error("batch failed at offset %s: %s", offset, e)
        checkpoint_path.write_text(str(offset))
        raise
    pages += res["pages"]
    total["fetched"] += res["fetched"]
    total["stored"] += res["stored_for_states"]
    offset = res["next_offset"]
    checkpoint_path.write_text(str(offset))
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM mandi_prices")
        n = cur.fetchone()[0]
    logging.info("offset=%s fetched=%s stored=%s db_rows=%s",
                 offset, total["fetched"], total["stored"], n)
    if res["fetched"] == 0:
        break

with conn.cursor() as cur:
    cur.execute("SELECT state, count(*), count(DISTINCT commodity) FROM mandi_prices GROUP BY state")
    for r in cur.fetchall():
        logging.info("FINAL %s: %s rows, %s commodities", *r)
    cur.execute("SELECT count(DISTINCT commodity) FROM commodities")
    logging.info("commodities seen: %s", cur.fetchone()[0])
logging.info("BACKFILL COMPLETE: %s", total)
