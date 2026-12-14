#!/usr/bin/env python3
"""Ingest real daily weather for every state into features.weather_daily.

    python lab/ingest_weather.py [--start 2020-01-01] [--end YYYY-MM-DD]
                                 [--states "Punjab,Gujarat"] [--dry-run]

Source: NASA POWER (power.larc.nasa.gov), community AG, parameters
PRECTOTCORR (precipitation, mm/day), T2M_MAX and T2M_MIN (deg C at 2 m).
POWER is public, keyless and reanalysis-based, which is the honest option for a
repo with no licensed IMD feed: it is *gridded reanalysis*, not a station
reading, and the `source` column says so on every row.

Region geometry: a state's point is the mean coordinate of its markets in
market_intel.geo_entity. States with no coordinated market are skipped and
named in the summary — they are missing because their markets have no
coordinates, not because weather does not exist there.

Idempotent: rows upsert on (region_type, region_name, obs_date), so a re-run
repairs gaps instead of duplicating them. POWER's -999 fill becomes NULL, never
0.0 mm of rain.
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402

POWER = ("https://power.larc.nasa.gov/api/temporal/daily/point"
         "?parameters=PRECTOTCORR,T2M_MAX,T2M_MIN&community=AG"
         "&longitude={lon:.4f}&latitude={lat:.4f}"
         "&start={start}&end={end}&format=JSON&time-standard=UTC")
FILL = -999.0
RETRIES = 3


def state_points(cur):
    cur.execute(
        """SELECT state_name, avg(lat) AS lat, avg(lon) AS lon,
                  count(*) FILTER (WHERE geo_status = 'coordinated') AS coordinated
             FROM market_intel.geo_entity
            WHERE lat IS NOT NULL AND lon IS NOT NULL
            GROUP BY 1
            ORDER BY 1"""
    )
    return cur.fetchall()


def uncoordinated_states(cur):
    cur.execute(
        """SELECT state_name, count(*)
             FROM market_intel.geo_entity
            WHERE geo_status = 'missing_coordinates'
            GROUP BY 1 ORDER BY 2 DESC"""
    )
    return cur.fetchall()


def fetch(lat, lon, start, end):
    url = POWER.format(lat=lat, lon=lon, start=start.strftime("%Y%m%d"),
                       end=end.strftime("%Y%m%d"))
    last = None
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(url, timeout=90) as resp:
                return json.load(resp)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(2 ** attempt * 2)
    raise RuntimeError(f"POWER fetch failed after {RETRIES} tries: {last}")


def clean(value):
    if value is None:
        return None
    v = float(value)
    return None if v <= FILL else round(v, 2)


def main(args):
    with connect() as conn, conn.cursor() as cur:
        cur.execute("SET statement_timeout = '600s';")
        points = state_points(cur)
        missing = uncoordinated_states(cur)
        wanted = ({s.strip().upper() for s in args.states.split(",")}
                  if args.states else None)

        total = 0
        started = dt.datetime.now()
        for state, lat, lon, coordinated in points:
            if wanted and state.upper() not in wanted:
                continue
            payload = fetch(float(lat), float(lon), args.start, args.end)
            params = payload["properties"]["parameter"]
            rows = [(state, d, clean(params["PRECTOTCORR"].get(d)),
                     clean(params["T2M_MAX"].get(d)), clean(params["T2M_MIN"].get(d)))
                    for d in params["PRECTOTCORR"]]
            if args.dry_run:
                print(f"  {state}: {len(rows)} days from {float(lat):.2f},"
                      f"{float(lon):.2f} ({coordinated} coordinated markets)")
                continue
            cur.executemany(
                """INSERT INTO features.weather_daily
                       (region_type, region_name, obs_date, rainfall_mm,
                        temp_max_c, temp_min_c, source)
                   VALUES ('state', %s, %s, %s, %s, %s,
                           'NASA POWER PRECTOTCORR,T2M_MAX,T2M_MIN (AG, reanalysis)')
                   ON CONFLICT (region_type, region_name, obs_date) DO UPDATE
                      SET rainfall_mm = EXCLUDED.rainfall_mm,
                          temp_max_c = EXCLUDED.temp_max_c,
                          temp_min_c = EXCLUDED.temp_min_c,
                          ingested_at = now()""",
                [(state, d, r, tx, tn) for (state, d, r, tx, tn) in rows],
            )
            conn.commit()
            total += len(rows)
            print(f"  {state}: {len(rows)} days upserted")
            time.sleep(1.5)

        if missing:
            print("\nstates with markets but no coordinates (weather not"
                  " ingested at state level):")
            for state, n in missing:
                print(f"  {state}: {n} markets")
        print(f"\n{total} rows in {(dt.datetime.now() - started).seconds}s")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--start", default="2020-01-01")
    ap.add_argument("--end", default=(dt.date.today()
                                      - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--states", default=None)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    a.start = dt.date.fromisoformat(a.start)
    a.end = dt.date.fromisoformat(a.end)
    raise SystemExit(main(a))
