"""Calendar gap ledger (Phase 2).

For every (commodity, state, district, market) series the days between the
first and last observation are compared against a plain calendar. Each
contiguous run of missing days becomes one row in market_intel.calendar_gaps.

The class of a missing day is not decided here. market_intel.v_gap_day_class
(migration 018) holds the evidence for every calendar day:

feed_live:*          another series has rows that day, so the feed was up and
                     this series simply was not reported -> upstream_gap
known_upstream:*     a curated source absence -> upstream_gap
feed_covered:*       a successful ingestion attempt asked and got nothing ->
                     upstream_gap
no_request_evidence  nobody can show the source was asked -> ingest_gap: the
                     stall is ours until proven otherwise.

This module only splits each series' gap into runs of one class, so every row
carries an honest class and the evidence that produced it.
"""
from collections import Counter
from datetime import timedelta

GAPS_SQL = """
CREATE TEMP TABLE tmp_series_gaps ON COMMIT DROP AS
WITH observed AS (
    SELECT state_name, district_name, market_name, commodity_name, arrival_date
      FROM market_intel.mandi_prices
     GROUP BY 1, 2, 3, 4, 5
), lagged AS (
    SELECT state_name, district_name, market_name, commodity_name, arrival_date,
           lag(arrival_date) OVER (
               PARTITION BY state_name, district_name, market_name, commodity_name
               ORDER BY arrival_date) AS prev_date
      FROM observed
)
SELECT state_name, district_name, market_name, commodity_name,
       prev_date + 1 AS gap_start,
       arrival_date - 1 AS gap_end,
       arrival_date - prev_date - 1 AS gap_days
  FROM lagged
 WHERE prev_date IS NOT NULL AND arrival_date - prev_date > 1
"""

DAY_CLASS_SQL = """
SELECT day, gap_class, evidence
  FROM market_intel.v_gap_day_class
"""

INSERT_SQL = """
INSERT INTO market_intel.calendar_gaps
       (state_name, district_name, market_name, commodity_name, gap_start,
        gap_end, gap_days, gap_class, evidence, feed_days_covered, run_id)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (state_name, district_name, market_name, commodity_name,
             gap_start, gap_end) DO NOTHING
"""

NO_EVIDENCE = "no_request_evidence"

BATCH = 5000


def day_classes(conn) -> dict:
    """day -> (gap_class, evidence) for every day in the observed span."""
    with conn.cursor() as cur:
        cur.execute(DAY_CLASS_SQL)
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def classify(gap_start, gap_end, day_class):
    """Split one gap range into (start, end, class, evidence_days, evidence) runs.

    A day missing from day_class has no evidence behind it and is an
    ingest_gap, which keeps the ledger conservative if the view is stale.
    """
    runs = []
    run_start = gap_start
    run_class = None
    covered = 0
    evidence = None
    prev = gap_start
    day = gap_start
    while day <= gap_end:
        cls, day_evidence = day_class.get(day, ("ingest_gap", NO_EVIDENCE))
        if run_class is not None and cls != run_class:
            runs.append((run_start, prev, run_class, covered, evidence))
            run_start = day
            covered = 0
            evidence = None
        run_class = cls
        if day_evidence != NO_EVIDENCE:
            covered += 1
            evidence = evidence or day_evidence
        prev = day
        day += timedelta(days=1)
    runs.append((run_start, gap_end, run_class, covered, evidence))
    return runs


def refresh(conn, run_id: str) -> Counter:
    """Rebuild the gap ledger. Idempotent: the table is derived."""
    stats = Counter()
    day_class = day_classes(conn)
    # One explicit transaction: tmp_series_gaps is ON COMMIT DROP and the
    # server-side cursor needs a transaction block, while the app connection
    # is autocommit — without this the temp table is dropped before the read
    # starts and the DELETE below has already committed.
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(GAPS_SQL)

        insert_cur = conn.cursor()
        insert_cur.execute("DELETE FROM market_intel.calendar_gaps")
        batch = []
        with conn.cursor(name="phase2_gaps") as read_cur:
            read_cur.itersize = BATCH
            read_cur.execute(
                """SELECT state_name, district_name, market_name, commodity_name,
                          gap_start, gap_end
                     FROM tmp_series_gaps
                    ORDER BY commodity_name, state_name, market_name, gap_start"""
            )
            for state_name, district, market, commodity, gap_start, gap_end in read_cur:
                for start, end, cls, covered, evidence in classify(
                        gap_start, gap_end, day_class):
                    days = end.toordinal() - start.toordinal() + 1
                    batch.append((state_name, district, market, commodity, start,
                                  end, days, cls, evidence or NO_EVIDENCE, covered,
                                  run_id))
                    stats[cls] += 1
                    stats[f"{cls}_days"] += days
                    if len(batch) >= BATCH:
                        insert_cur.executemany(INSERT_SQL, batch)
                        batch.clear()
        if batch:
            insert_cur.executemany(INSERT_SQL, batch)
        insert_cur.close()
    stats["gaps"] = stats["upstream_gap"] + stats["ingest_gap"]
    stats["gap_days"] = stats["upstream_gap_days"] + stats["ingest_gap_days"]
    return stats


def longest(conn, limit: int = 10, gap_class: str | None = None):
    sql = """SELECT gap_class, commodity_name, state_name, market_name,
                    gap_start, gap_end, gap_days, evidence
               FROM market_intel.calendar_gaps"""
    params = []
    if gap_class:
        sql += " WHERE gap_class = %s"
        params.append(gap_class)
    sql += " ORDER BY gap_days DESC, gap_start LIMIT %s"
    params.append(limit)
    with conn.cursor() as cur:
        cur.execute(sql, tuple(params))
        return cur.fetchall()


def summary(conn):
    with conn.cursor() as cur:
        cur.execute(
            """SELECT gap_class, count(*) AS gaps, sum(gap_days) AS days,
                      count(DISTINCT (commodity_name, state_name, market_name)) AS series
                 FROM market_intel.calendar_gaps
                GROUP BY 1
                ORDER BY 1"""
        )
        return cur.fetchall()


def global_holes(conn, min_series: int = 5):
    """Days absent for many series at once: the feed-level holes."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT d::date AS day, count(*) AS series_absent
                 FROM market_intel.calendar_gaps g,
                      generate_series(g.gap_start, g.gap_end, interval '1 day') d
                GROUP BY 1
               HAVING count(*) >= %s
                ORDER BY 1""",
            (min_series,),
        )
        return cur.fetchall()
