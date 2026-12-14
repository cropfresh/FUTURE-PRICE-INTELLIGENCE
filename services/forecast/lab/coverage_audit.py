#!/usr/bin/env python3
"""Coverage audit: which days are thin, which gaps are really upstream, and is
the top of the catalogue still continuous?

    python lab/coverage_audit.py                 # audit only, no writes
    python lab/coverage_audit.py --apply         # record verified gaps
    python lab/coverage_audit.py --rebuild       # also rebuild the marts
    python lab/coverage_audit.py --json out.json

What "verified" means here: a gap is recorded in
market_intel.known_upstream_gaps only when a live probe of the data.gov.in
history resource finds no rows on sample days inside the run. An archive that
stops before the run is supporting evidence, never proof by itself — archives
lag the API, and a stale archive does not mean the API lost the days. The
evidence column carries the probe results (and the archive facts), so a reader
never has to trust the verdict. Without DATA_GOV_API_KEY nothing is recorded:
an unprobed run is undecided, not verified.

A day is *thin* when it carries fewer than THIN_SHARE of the median distinct
markets seen in the preceding 90 days. Thin days are not "gaps" — markets
close, festivals stop arrivals — but a run of thin days is a coverage hole and
is reported as one.
"""
import argparse
import datetime as dt
import glob
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import config  # noqa: E402
from app.db import connect  # noqa: E402

THIN_SHARE = 0.05
SLI_TOP_SERIES = 200
SLI_MONTHS_REQUIRED = 24
SLI_WINDOW_MONTHS = 26
ARCHIVE_GLOB = os.path.join(os.path.dirname(__file__), "..", "downloads",
                            "mandi_daily_*.parquet")


def archive_coverage():
    """Last Arrival_Date and size of every yearly archive on disk."""
    out = {}
    try:
        import pyarrow.parquet as pq
        import pyarrow.compute as pc
    except ImportError:
        return out
    for path in sorted(glob.glob(ARCHIVE_GLOB)):
        year = os.path.basename(path).split("_")[-1].split(".")[0]
        try:
            table = pq.read_table(path, columns=["Arrival_Date"])
            last = pc.max(table["Arrival_Date"]).as_py()
            out[year] = {"last_date": last,
                         "bytes": os.path.getsize(path),
                         "path": os.path.basename(path)}
        except Exception as exc:  # an unreadable archive is itself evidence
            out[year] = {"error": str(exc)[:200],
                         "bytes": os.path.getsize(path)}
    return out


def daily_coverage(cur, days):
    cur.execute(
        """SELECT arrival_date, count(*) AS rows,
                  count(DISTINCT market_name) AS markets
             FROM market_intel.mandi_prices
            WHERE arrival_date >= current_date - %s
            GROUP BY 1 ORDER BY 1""",
        (days,),
    )
    return {d: (int(n), int(m)) for d, n, m in cur.fetchall()}


def thin_runs(coverage, days):
    """Contiguous runs of missing or thin days in the audited window."""
    if not coverage:
        return []
    start = min(coverage)
    end = max(coverage)
    series = []
    d = start
    while d <= end:
        series.append((d, coverage.get(d, (0, 0))))
        d += dt.timedelta(days=1)
    baseline = sorted(m for _, (n, m) in series if n > 0)
    median_markets = baseline[len(baseline) // 2] if baseline else 0
    threshold = max(1, int(median_markets * THIN_SHARE))
    runs, run = [], None
    for d, (_, markets) in series:
        if markets < threshold:
            run = run or [d, d, 0]
            run[1] = d
            run[2] += 1
        elif run:
            runs.append(run)
            run = None
    if run:
        runs.append(run)
    return [{"gap_start": a, "gap_end": b, "days": n,
             "threshold_markets": threshold,
             "median_markets": median_markets} for a, b, n in runs]


def continuity_sli(cur):
    """Top-200 series by *recent* volume: months covered in the last 26 months.

    Ranking by all-time volume measures the catalogue's history, not its
    continuity — a series that last traded in 2021 would score zero and drag
    the SLI down while saying nothing about today's pipeline. Recent volume is
    what the serving path actually depends on.
    """
    window = (f"current_date - ({SLI_WINDOW_MONTHS} || ' months')::interval")
    cur.execute(
        f"""SELECT state_name, district_name, market_name, commodity_name,
                   count(*) AS rows
              FROM market_intel.mandi_prices
             WHERE arrival_date >= {window}
             GROUP BY 1, 2, 3, 4
             ORDER BY rows DESC
             LIMIT %s""",
        (SLI_TOP_SERIES,),
    )
    top = cur.fetchall()
    cur.execute(
        f"""SELECT p.state_name, p.district_name, p.market_name, p.commodity_name,
                   count(DISTINCT date_trunc('month', p.arrival_date)::date) AS months
              FROM market_intel.mandi_prices p
             WHERE (p.state_name, p.district_name, p.market_name, p.commodity_name)
                   IN (SELECT s.state_name, s.district_name, s.market_name,
                              s.commodity_name
                         FROM market_intel.mandi_prices s
                        WHERE s.arrival_date >= {window}
                        GROUP BY 1, 2, 3, 4
                        ORDER BY count(*) DESC LIMIT %s)
               AND p.arrival_date >= {window}
             GROUP BY 1, 2, 3, 4""",
        (SLI_TOP_SERIES,),
    )
    covered = {(r[0], r[1], r[2], r[3]): int(r[4]) for r in cur.fetchall()}
    passing = sum(1 for r in top
                  if covered.get((r[0], r[1], r[2], r[3]),
                                 0) >= SLI_MONTHS_REQUIRED)
    # A strict 24-of-26 target is unreachable while the upstream hole removes
    # seven months from every series. The ratio below divides months covered by
    # months *spanned*, so continuity is still measurable during a hole.
    cur.execute(
        f"""SELECT p.state_name, p.district_name, p.market_name, p.commodity_name,
                   count(DISTINCT date_trunc('month', p.arrival_date)::date) AS months,
                   (extract(year FROM max(p.arrival_date)) * 12
                    + extract(month FROM max(p.arrival_date)))
                   - (extract(year FROM min(p.arrival_date)) * 12
                      + extract(month FROM min(p.arrival_date))) + 1 AS span
              FROM market_intel.mandi_prices p
             WHERE p.arrival_date >= {window}
               AND (p.state_name, p.district_name, p.market_name, p.commodity_name)
                   IN (SELECT s.state_name, s.district_name, s.market_name,
                              s.commodity_name
                         FROM market_intel.mandi_prices s
                        WHERE s.arrival_date >= {window}
                        GROUP BY 1, 2, 3, 4
                        ORDER BY count(*) DESC LIMIT %s)
             GROUP BY 1, 2, 3, 4""",
        (SLI_TOP_SERIES,),
    )
    spans = {(r[0], r[1], r[2], r[3]): (int(r[4]), max(1, int(r[5])))
             for r in cur.fetchall()}
    ratios = [m / s for k, (m, s) in spans.items() if k in
              {(r[0], r[1], r[2], r[3]) for r in top}]
    ratios.sort()
    worst = sorted(top, key=lambda r: covered.get((r[0], r[1], r[2], r[3]), 0))[:5]
    return {
        "series": len(top),
        "passing": passing,
        "sli": passing / len(top) if top else 0.0,
        "window_months": SLI_WINDOW_MONTHS,
        "months_required": SLI_MONTHS_REQUIRED,
        "median_months": (sorted(covered.values())[len(covered) // 2]
                          if covered else 0),
        "median_coverage_ratio": ratios[len(ratios) // 2] if ratios else 0.0,
        "worst": [{"series": f"{r[0]} / {r[2]} / {r[3]}",
                   "months": covered.get((r[0], r[1], r[2], r[3]), 0)}
                  for r in worst],
    }


def probe_day(client, api_key, day):
    """Rows the live history resource still holds for one Arrival_Date.

    One request (limit=1) reads the server-side `total`, so a probe costs one
    call instead of paging a whole day.
    """
    import httpx

    from lab.backfill_history import HISTORY_URL, redact

    params = {"api-key": api_key, "format": "json", "limit": 1,
              "filters[Arrival_Date]": day.strftime("%d/%m/%Y")}
    last: Exception | None = None
    for _ in range(3):
        try:
            resp = client.get(HISTORY_URL, params=params)
            if resp.status_code >= 500:
                raise RuntimeError(f"HTTP {resp.status_code}")
            resp.raise_for_status()
            return int(resp.json().get("total") or 0)
        except (httpx.HTTPError, ValueError) as exc:
            last = exc
    raise RuntimeError(redact(f"probe failed: {type(last).__name__}: {last}",
                              api_key))


def _sample_days(run, probe_days):
    """Evenly spread probe days inside a run: start, then one every `step`."""
    step = max(1, run["days"] // max(1, probe_days))
    picks, day = [], run["gap_start"]
    while len(picks) < probe_days and day <= run["gap_end"]:
        picks.append(day)
        day += dt.timedelta(days=step)
    return picks


def record_gaps(cur, runs, archives, client, api_key, probe_days=2):
    """Record only runs a live probe proves upstream-empty.

    A run the probe finds rows for is recoverable work (a backfill, not an
    upstream loss) and is left out; a run whose probe errors stays undecided.
    """
    written = recoverable = undecided = 0
    for run in runs:
        samples = _sample_days(run, probe_days)
        try:
            totals = [(d, probe_day(client, api_key, d)) for d in samples]
        except RuntimeError as exc:
            undecided += 1
            print(f"  undecided {run['gap_start']}..{run['gap_end']}: {exc}")
            continue
        if any(total for _, total in totals):
            recoverable += 1
            print(f"  recoverable {run['gap_start']}..{run['gap_end']}: "
                  + ", ".join(f"{total} rows on {d}" for d, total in totals))
            continue
        year = str(run["gap_start"].year)
        arc = archives.get(year) or archives.get(str(int(year) + 1)) or {}
        evidence = ("probe of the history resource: "
                    + ", ".join(f"{d} total=0" for d, _ in totals)
                    + (f"; archive {arc.get('path')} last_date="
                       f"{arc.get('last_date')}" if arc.get("path") else ""))
        cur.execute(
            """INSERT INTO market_intel.known_upstream_gaps
                   (gap_start, gap_end, source, reason, evidence)
               SELECT %s, %s, 'data.gov.in history resource', %s, %s
               WHERE NOT EXISTS (
                   SELECT 1 FROM market_intel.known_upstream_gaps
                    WHERE gap_start = %s AND gap_end = %s)""",
            (run["gap_start"], run["gap_end"],
             f"verified upstream hole: {run['days']} days with <"
             f" {run['threshold_markets']} markets reporting",
             evidence, run["gap_start"], run["gap_end"]),
        )
        written += cur.rowcount
    print(f"  gaps: {written} verified upstream, {recoverable} recoverable,"
          f" {undecided} undecided")
    return written


def reverify_recorded(cur, client, api_key):
    """Re-probe existing archive-sourced rows; delete the ones the API disproves.

    An archive-verified row claims upstream absence. If the API serves rows for
    a sample day, the claim is false: the days are recoverable, and keeping the
    row would hide work behind a wrong verdict.
    """
    cur.execute("SELECT gap_start, gap_end FROM market_intel.known_upstream_gaps"
                " WHERE source LIKE %s ORDER BY 1", ("data.gov.in%",))
    checked = corrected = confirmed = 0
    for start, end in cur.fetchall():
        day = start + (end - start) // 2
        checked += 1
        try:
            total = probe_day(client, api_key, day)
        except RuntimeError as exc:
            print(f"  undecided {start}..{end}: {exc}")
            continue
        if total:
            cur.execute("DELETE FROM market_intel.known_upstream_gaps"
                        " WHERE gap_start = %s AND gap_end = %s"
                        " AND source LIKE %s",
                        (start, end, "data.gov.in%"))
            corrected += 1
            print(f"  reclassified {start}..{end}: history resource holds"
                  f" {total} rows on {day}, so this is recoverable, not"
                  f" upstream")
        else:
            confirmed += 1
    print(f"  reverify: {checked} checked, {corrected} reclassified,"
          f" {confirmed} confirmed")
    return {"checked": checked, "reclassified": corrected,
            "confirmed": confirmed}


def rebuild_marts(conn, run_id, do_gaps, replace=False):
    from app.phase2 import gaps, quality

    series = quality.refresh(conn, run_id)
    conn.commit()
    stats = {}
    if do_gaps:
        # calendar_gaps upserts with ON CONFLICT DO NOTHING, so a rebuild only
        # rewrites rows whose run_id/evidence changed. --replace-gaps clears it
        # first, inside the same transaction, for a true regeneration.
        with conn.cursor() as cur:
            if replace:
                cur.execute("TRUNCATE market_intel.calendar_gaps")
        stats = dict(gaps.refresh(conn, run_id))
        conn.commit()
    return {"quality_series": series, "calendar_gaps": stats}


def parity(cur):
    """Do the marts account for every canonical row, exactly?"""
    cur.execute("SELECT count(*) FROM market_intel.mandi_prices")
    canonical = cur.fetchone()[0]
    cur.execute("SELECT coalesce(sum(row_count), 0)"
                " FROM market_intel.commodity_mandi_data_quality")
    mart = cur.fetchone()[0]
    return {"canonical_rows": canonical, "quality_row_count": mart,
            "delta": mart - canonical}


def main(args):
    run_id = f"coverage-audit-{dt.datetime.now():%Y%m%d%H%M%S}"
    report = {"run_id": run_id, "audited_days": args.days}
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SET statement_timeout = '900s';"
                    " SET work_mem = '1GB'; SET enable_nestloop = off;")
        cov = daily_coverage(cur, args.days)
        runs = thin_runs(cov, args.days)
        archives = archive_coverage()
        sli = continuity_sli(cur)

        print(f"== coverage, last {args.days} days ==")
        print(f"  days with data: {len(cov)}")
        for run in runs:
            print(f"  hole {run['gap_start']} .. {run['gap_end']}"
                  f" ({run['days']}d, under {run['threshold_markets']}"
                  f" markets vs median {run['median_markets']})")
        print("\n== archive evidence ==")
        for year, info in archives.items():
            print(f"  {year}: last_date={info.get('last_date')}"
                  f" bytes={info.get('bytes')}")
        print("\n== continuity SLI ==")
        print(f"  top {sli['series']} series: {sli['passing']} with"
              f" >= {sli['months_required']} of the last"
              f" {sli['window_months']} months ({sli['sli']:.1%});"
              f" median {sli['median_months']} months,"
              f" median coverage ratio"
              f" {sli['median_coverage_ratio']:.1%} of the spanned months")
        for row in sli["worst"]:
            print(f"    {row['series']}: {row['months']} months")

        report.update({"runs": [{k: str(v) for k, v in r.items()} for r in runs],
                       "archives": {k: {kk: str(vv) for kk, vv in v.items()}
                                    for k, v in archives.items()},
                       "sli": sli})

        if args.apply or args.reverify:
            api_key = config.DATA_GOV_API_KEY
            if not api_key:
                print("\nDATA_GOV_API_KEY is not set: upstream probes are"
                      " impossible, so nothing is recorded (fail-closed)")
            else:
                import logging

                import httpx

                logging.getLogger("httpx").setLevel(logging.WARNING)
                with httpx.Client(timeout=30,
                                  headers={"User-Agent": "curl/8.5.0"}) as client:
                    if args.reverify:
                        report["reverified"] = reverify_recorded(cur, client,
                                                                 api_key)
                        conn.commit()
                    if args.apply:
                        written = record_gaps(cur, runs, archives, client,
                                              api_key, args.probe_days)
                        conn.commit()
                        print(f"\nrecorded {written} newly verified upstream"
                              f" gap rows")
                        report["gaps_recorded"] = written

        if args.rebuild:
            stats = rebuild_marts(conn, run_id, do_gaps=args.rebuild_gaps,
                                  replace=args.replace_gaps)
            p = parity(cur)
            print(f"\nrebuilt marts: {stats}")
            print(f"parity: canonical {p['canonical_rows']} vs quality mart"
                  f" {p['quality_row_count']} (delta {p['delta']})")
            report["rebuild"] = stats
            report["parity"] = p

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=400)
    ap.add_argument("--apply", action="store_true",
                    help="record verified gaps in known_upstream_gaps")
    ap.add_argument("--probe-days", type=int, default=2,
                    help="sample days probed per run before a gap is recorded"
                         " (default 2)")
    ap.add_argument("--reverify", action="store_true",
                    help="re-probe existing archive-sourced gap rows and drop"
                         " the ones the history resource disproves")
    ap.add_argument("--rebuild", action="store_true",
                    help="rebuild the quality mart (and calendar gaps)")
    ap.add_argument("--rebuild-gaps", action="store_true",
                    help="with --rebuild, also rebuild the 7.5M-row calendar_gaps")
    ap.add_argument("--replace-gaps", action="store_true",
                    help="with --rebuild-gaps, truncate calendar_gaps first")
    ap.add_argument("--json", default=None)
    raise SystemExit(main(ap.parse_args()))
