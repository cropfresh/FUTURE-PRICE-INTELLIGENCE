import os


def env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name, default)


DATABASE_URL = env("DATABASE_URL", "postgres://cropfresh:cropfresh-dev-only@localhost:5432/market_intel")
REDIS_URL = env("REDIS_URL", "redis://localhost:6379/0")
DATA_GOV_API_KEY = env("DATA_GOV_API_KEY", "")
# Bearer-style token required on every mutating /admin/* endpoint. Empty or
# unset means admin write endpoints fail closed (503), not open.
ADMIN_API_TOKEN = env("ADMIN_API_TOKEN", "")
# Comma-separated states to keep, or empty/ALL to keep the whole feed (India-wide).
INGEST_STATES = [s.strip() for s in env("INGEST_STATES", "Karnataka,Andhra Pradesh,Tamil Nadu").split(",") if s.strip() and s.strip().upper() != "ALL"]

DATA_GOV_RESOURCE = "9ef84268-d588-465a-a308-a864a43d0070"
DATA_GOV_BASE = f"https://api.data.gov.in/resource/{DATA_GOV_RESOURCE}"

# The shared documentation key rate-limits after a few rapid calls; a registered
# key has higher limits. Ingestion paginates slowly and backs off on 429.
PAGE_SIZE = 100
PAGE_PAUSE_SECONDS = 1.5
MAX_RETRIES = 5
BACKOFF_BASE_SECONDS = 5.0
