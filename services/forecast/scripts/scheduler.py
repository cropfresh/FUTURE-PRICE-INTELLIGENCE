#!/usr/bin/env python3
"""In-container scheduler: runs the daily job at 22:00 IST every day.

FPI-003: the job used to live in a laptop cron; now it ships inside the API
image and runs as a compose service (docker-compose.yml → `scheduler`).
Configure with FPI_RUN_HOUR_IST (default "22:00"). The evening slot matters:
data.gov.in replaces its snapshot at ~08:30 IST and only holds the current
day, so the run must happen after the day's arrivals are published.
FPI_SCHEDULER=0 or FPI_SCHEDULER_OFF=1 keeps the process idle (for one-shot
debugging).
"""
import datetime as dt
import logging
import os
import subprocess
import time
from zoneinfo import ZoneInfo

log = logging.getLogger("scheduler")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")

IST = ZoneInfo("Asia/Kolkata")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))


def next_run(hour_min: str, now: dt.datetime | None = None) -> dt.datetime:
    hour, minute = (int(p) for p in hour_min.split(":"))
    now = now or dt.datetime.now(IST)
    run_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if run_at <= now:
        run_at += dt.timedelta(days=1)
    return run_at


def main() -> None:
    if os.environ.get("FPI_SCHEDULER", "1") == "0" or os.environ.get("FPI_SCHEDULER_OFF") == "1":
        log.info("scheduler disabled by env; idling")
        while True:
            time.sleep(3600)
    hour_min = os.environ.get("FPI_RUN_HOUR_IST", "22:00")
    while True:
        hb = os.path.join(os.environ.get("FPI_LOG_DIR", "/app/logs"), "scheduler_heartbeat")
        try:
            os.makedirs(os.path.dirname(hb), exist_ok=True)
            with open(hb, "w") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass  # heartbeat is best-effort; the job still runs
        run_at = next_run(hour_min)
        wait_s = max(1, (run_at - dt.datetime.now(IST)).total_seconds())
        log.info("next daily job at %s IST (sleeping %.0f s)", run_at.isoformat(), wait_s)
        time.sleep(wait_s)
        log.info("starting daily job")
        hb = os.path.join(os.environ.get("FPI_LOG_DIR", "/app/logs"), "scheduler_heartbeat")
        try:
            os.makedirs(os.path.dirname(hb), exist_ok=True)
            with open(hb, "w") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass  # heartbeat is best-effort; the job still runs
        result = subprocess.run(["bash", os.path.join(SCRIPT_DIR, "run_daily.sh")])
        log.info("daily job exit=%d", result.returncode)


if __name__ == "__main__":
    main()
