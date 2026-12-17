"""Deterministic fixture for the CI database.

The integration tests in ``tests/`` exercise the real API and the real Phase 1
builders against a populated database. CI starts from an empty Postgres, so
this script inserts a small, deterministic India-shaped dataset (Tomato/Ragi,
fresh and stale states, geocoded mandis, backtest rows and stored forecasts)
and then runs the same masters/aggregates builders the daily job uses.

Safety: the script refuses to run when ``mandi_prices`` already has rows unless
``--force`` is passed. It only inserts fixture rows and deletes only rows it
previously created itself (``source = 'ci-seed-only'``); real feed data is
never touched. Use it on a throwaway/CI database, not on the shared dev
database.

Run from ``services/forecast``::

    DATABASE_URL=... python scripts/ci_seed.py
"""

import argparse
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import psycopg  # noqa: E402

from app import config  # noqa: E402
from app.phase1 import build_aggregates, build_masters  # noqa: E402

TODAY = dt.date.today()
SOURCE = "ci-seed-only"

# One geocoded mandi per state keeps the geo cascade's >=20-state floor real.
# Karnataka is added by the Tomato/Ragi fixtures below.
STATE_CENTRES = [
    ("Andhra Pradesh", 16.5131, 80.5165),
    ("Arunachal Pradesh", 27.0844, 93.6053),
    ("Assam", 26.1433, 91.7898),
    ("Bihar", 25.5941, 85.1376),
    ("Chhattisgarh", 21.2514, 81.6296),
    ("Goa", 15.4909, 73.8278),
    ("Gujarat", 23.2156, 72.6369),
    ("Haryana", 30.7333, 76.7794),
    ("Himachal Pradesh", 31.1048, 77.1734),
    ("Jharkhand", 23.3441, 85.3096),
    ("Kerala", 8.5241, 76.9366),
    ("Madhya Pradesh", 23.2599, 77.4126),
    ("Maharashtra", 19.0760, 72.8777),
    ("Manipur", 24.8170, 93.9368),
    ("Meghalaya", 25.5788, 91.8933),
    ("Mizoram", 23.7271, 92.7176),
    ("Nagaland", 25.6751, 94.1086),
    ("Odisha", 20.2961, 85.8245),
    ("Punjab", 30.7333, 76.7794),
    ("Rajasthan", 26.9124, 75.7873),
    ("Sikkim", 27.3389, 88.6065),
    ("Tamil Nadu", 13.0827, 80.2707),
    ("Telangana", 17.3850, 78.4867),
    ("Uttar Pradesh", 26.8467, 80.9462),
    ("Uttarakhand", 30.3165, 78.0322),
    ("West Bengal", 22.5726, 88.3639),
]

# Andhra Pradesh: fresh Tomato, forecasted and passing the held-out gate.
AP_TOMATO = [
    ("Guntur", "Guntur", 16.3067, 80.4365),
    ("Kurnool", "Kurnool", 15.8281, 78.0373),
    ("Anantapur", "Anantapur", 14.6819, 77.6006),
    ("Chittoor", "Chittoor", 13.2172, 79.1003),
    ("Kadapa", "YSR Kadapa", 14.4674, 78.8241),
    ("Nellore", "SPSR Nellore", 14.4426, 79.9865),
    ("Vijayawada", "Krishna", 16.5062, 80.6480),
    ("Tirupati", "Tirupati", 13.6288, 79.4192),
]

# Karnataka: the feed stopped reporting Tomato here 40 days ago. This is the
# stale-selection regression the crop view must explain, not hide.
KA_TOMATO = [
    ("Kolar", "Kolar", 13.1357, 78.1326),
    ("Kolar APMC", "Kolar", 13.1400, 78.1400),
    ("Bengaluru", "Bengaluru Urban", 12.9716, 77.5946),
    ("Tumakuru", "Tumakuru", 13.3409, 77.1010),
]

# Ragi is stale everywhere near Kolar, so rates-nearby must list mandis with
# price: null (no invented rates).
RAGI_KA = [
    ("Kolar", "Kolar", 13.1357, 78.1326),
    ("Bengaluru", "Bengaluru Urban", 12.9716, 77.5946),
]
RAGI_MH = [("Pune", "Pune", 18.5204, 73.8567)]

# 130 backtested pairs keep the accuracy-gate coverage tests meaningful. The
# generated mandis are spread across the states above (Karnataka is excluded
# so its Tomato selection stays stale).
GENERATED_PAIRS = 130 - len(AP_TOMATO) - len(KA_TOMATO)


def _price_rows(commodity, mandi, state, district, end_date, days, base):
    rows = []
    for i in range(days):
        day = end_date - dt.timedelta(days=days - 1 - i)
        price = base + (i % 7) * 12 + ((i // 7) % 3) * 5
        rows.append((commodity, mandi, state, district, day,
                     price - 50, price + 50, price, SOURCE))
    return rows


def _insert_prices(cur, rows):
    cur.executemany(
        """INSERT INTO mandi_prices
               (commodity, mandi, state, district, arrival_date,
                min_price, max_price, modal_price, source)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT DO NOTHING""",
        rows,
    )
    # Mirror into the canonical store: daily_job.top_commodities and the
    # accuracy views read market_intel.mandi_prices, which scripts/sql/001
    # creates just before the seed runs. (commodity, mandi, state, district,
    # arrival_date, min, max, modal, source) ->
    # (commodity_name, market_name, state_name, district_name, ...).
    cur.executemany(
        """INSERT INTO market_intel.mandi_prices
               (state_name, district_name, market_name, commodity_name,
                variety, grade, arrival_date, min_price, max_price,
                modal_price, source_file)
           VALUES (%s, %s, %s, %s, NULL, NULL, %s, %s, %s, %s, %s)
           ON CONFLICT DO NOTHING""",
        [(r[2], r[3], r[1], r[0], r[4], r[5], r[6], r[7], SOURCE)
         for r in rows],
    )


def _insert_geo(cur, mandi, state, district, lat, lon):
    cur.execute(
        """INSERT INTO mandi_geo
               (mandi, state, district, lat, lon, matched_on, matched_at)
           VALUES (%s, %s, %s, %s, %s, %s, now())
           ON CONFLICT (mandi) DO UPDATE SET
               state = EXCLUDED.state, district = EXCLUDED.district,
               lat = EXCLUDED.lat, lon = EXCLUDED.lon,
               matched_on = EXCLUDED.matched_on, matched_at = now()""",
        (mandi, state, district, lat, lon, SOURCE),
    )


def _generated_mandis():
    out = []
    for i in range(GENERATED_PAIRS):
        state, lat0, lon0 = STATE_CENTRES[i % len(STATE_CENTRES)]
        out.append((
            f"CI Mandi {i:03d}", state, f"CI District {i:03d}",
            lat0 + (i % 7) * 0.01, lon0 + (i % 5) * 0.01,
        ))
    return out


def _model_pairs():
    pairs = [(m, s) for m, _d, _la, _lo in AP_TOMATO for s in ("Andhra Pradesh",)]
    pairs += [(m, "Karnataka") for m, _d, _la, _lo in KA_TOMATO]
    pairs += [(m, s) for m, s, _d, _la, _lo in _generated_mandis()]
    return pairs


def seed(conn):
    generated = _generated_mandis()
    with conn.cursor() as cur:
        # Re-runs replace only the rows this fixture owns. The mandi_prices
        # unique key includes nullable variety/grade (NULLs never conflict),
        # and price_forecasts keys on generated_at, so plain ON CONFLICT is
        # not enough to keep the fixture idempotent.
        cur.execute("DELETE FROM mandi_prices WHERE source = %s", (SOURCE,))
        cur.execute("DELETE FROM market_intel.mandi_prices WHERE source_file = %s",
                    (SOURCE,))
        cur.execute("DELETE FROM futures_prices WHERE source = %s", (SOURCE,))
        cur.execute("DELETE FROM price_forecasts WHERE model_version = 'ci-seed'")

        # Geometry first (the cascade reads only this table).
        for mandi, district, lat, lon in AP_TOMATO:
            _insert_geo(cur, mandi, "Andhra Pradesh", district, lat, lon)
        for mandi, district, lat, lon in KA_TOMATO:
            _insert_geo(cur, mandi, "Karnataka", district, lat, lon)
        for mandi, district, lat, lon in RAGI_MH:
            _insert_geo(cur, mandi, "Maharashtra", district, lat, lon)
        for mandi, state, district, lat, lon in generated:
            _insert_geo(cur, mandi, state, district, lat, lon)

        # Raw prices: fresh Tomato in AP/generated states, stale Tomato in
        # Karnataka, stale Ragi in Karnataka, older Ragi in Maharashtra.
        for idx, (mandi, district, _la, _lo) in enumerate(AP_TOMATO):
            _insert_prices(cur, _price_rows(
                "Tomato", mandi, "Andhra Pradesh", district,
                TODAY, 40, 1800 + idx * 10))
        for idx, (mandi, district, _la, _lo) in enumerate(KA_TOMATO):
            _insert_prices(cur, _price_rows(
                "Tomato", mandi, "Karnataka", district,
                TODAY - dt.timedelta(days=40), 40, 1900 + idx * 10))
        for idx, (mandi, state, district, _la, _lo) in enumerate(generated):
            _insert_prices(cur, _price_rows(
                "Tomato", mandi, state, district, TODAY, 40, 1700 + idx * 3))
        for idx, (mandi, district, _la, _lo) in enumerate(RAGI_KA):
            _insert_prices(cur, _price_rows(
                "Ragi (Finger Millet)", mandi, "Karnataka", district,
                TODAY - dt.timedelta(days=90), 30, 3000 + idx * 10))
        for mandi, district, _la, _lo in RAGI_MH:
            _insert_prices(cur, _price_rows(
                "Ragi (Finger Millet)", mandi, "Maharashtra", district,
                TODAY - dt.timedelta(days=40), 30, 3100))
        # Keep the crop-calendar seed coverage real (Onion/Potato have
        # calendars but are not part of the forecast/model fixtures).
        _insert_prices(cur, _price_rows(
            "Onion", "Nashik", "Maharashtra", "Nashik", TODAY, 5, 1200))
        _insert_prices(cur, _price_rows(
            "Potato", "Agra", "Uttar Pradesh", "Agra", TODAY, 5, 900))

        # A futures contract so the dashboard's futures strip has real rows.
        cur.execute(
            """INSERT INTO futures_prices
                   (commodity, exchange, contract_expiry, price, trade_date, source)
               VALUES ('TOMATO', 'NCDEX', %s, 2100, %s, %s)
               ON CONFLICT DO NOTHING""",
            (TODAY + dt.timedelta(days=30), TODAY, SOURCE),
        )

    # The real Phase 1 builders populate masters and daily aggregates.
    build_masters.run(conn)
    build_aggregates.run(conn)

    pairs = _model_pairs()
    now = dt.datetime.now(dt.timezone.utc)
    with conn.cursor() as cur:
        # 130 gate-passing pairs; values stay well inside the 12% gate and
        # average below the 5% tight-gate tier.
        for idx, (mandi, _state) in enumerate(pairs):
            mape = round(0.030 + (idx % 10) * 0.002, 4)
            holdout = round(mape + 0.001, 4)
            cur.execute(
                """INSERT INTO model_selection
                       (commodity, mandi, best_model, mape, holdout_mape,
                        naive_mape, per_model, folds, n_obs, tested_at)
                   VALUES (%s, %s, 'seasonal_naive', %s, %s, 0.09,
                           '{}'::jsonb, 4, 40, now())
                   ON CONFLICT (commodity, mandi) DO UPDATE SET
                       best_model = EXCLUDED.best_model,
                       mape = EXCLUDED.mape,
                       holdout_mape = EXCLUDED.holdout_mape,
                       naive_mape = EXCLUDED.naive_mape,
                       folds = EXCLUDED.folds,
                       n_obs = EXCLUDED.n_obs,
                       tested_at = now()""",
                ("Tomato", mandi, mape, holdout),
            )

        # Stored forecasts for the fresh AP mandis only. Ragi/Karnataka stay
        # forecast-free so the no_data paths are exercised.
        for idx, (mandi, _d, _la, _lo) in enumerate(AP_TOMATO):
            base = 2000 + idx * 10
            for horizon in range(1, 8):
                price = base + horizon * 2
                cur.execute(
                    """INSERT INTO price_forecasts
                           (commodity, mandi, forecast_for_date, horizon_days,
                            forecast_price, ci_low, ci_high, model, model_version,
                            historical_accuracy, generated_at, stale,
                            data_cutoff_date, aggregation_method,
                            forecast_generated_at, evaluation_status)
                       VALUES ('Tomato', %s, %s, %s, %s, %s, %s,
                               'seasonal_naive', 'ci-seed', 0.04, %s, false,
                               %s, 'mean_modal_price', %s, 'VALIDATED')
                       ON CONFLICT DO NOTHING""",
                    (mandi, TODAY + dt.timedelta(days=horizon), horizon,
                     price, price - 50, price + 50, now, TODAY, now),
                )
            for bucket, mape in (("1-3", 0.035), ("4-7", 0.040),
                                 ("8-14", 0.045)):
                cur.execute(
                    """INSERT INTO horizon_selection
                           (commodity, mandi, horizon_bucket, best_model,
                            mape, per_model, folds, n_obs, tested_at)
                       VALUES ('Tomato', %s, %s, 'seasonal_naive', %s,
                               '{}'::jsonb, 4, 40, now())
                       ON CONFLICT (commodity, mandi, horizon_bucket)
                       DO UPDATE SET mape = EXCLUDED.mape, tested_at = now()""",
                    (mandi, bucket, mape),
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force", action="store_true",
        help="seed even when mandi_prices is not empty (scratch DBs only)")
    args = parser.parse_args()

    conn = psycopg.connect(config.DATABASE_URL, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM mandi_prices")
            existing = cur.fetchone()[0]
        if existing and not args.force:
            raise SystemExit(
                "refusing to seed: mandi_prices already has rows "
                f"({existing}); pass --force only on a scratch database")
        seed(conn)
        with conn.cursor() as cur:
            cur.execute(
                """SELECT
                     (SELECT count(*) FROM mandi_prices),
                     (SELECT count(*) FROM mandi_geo),
                     (SELECT count(*) FROM model_selection),
                     (SELECT count(*) FROM price_forecasts)""")
            prices, geo, selections, forecasts = cur.fetchone()
        print(f"ci seed: {prices} prices, {geo} geo mandis, "
              f"{selections} model_selection, {forecasts} forecasts")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
