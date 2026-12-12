"""Seed data for the Phase 2 feature store (calendars, neighbour graph).

Everything here is PUBLISHED-IN-ADVANCE data: crop calendar, festival
calendar and mandi geometry contain no price information, so using them in
features cannot leak the label. Seeding is idempotent and safe to re-run.

Phase 2 (v2) keys everything to the Phase 1 masters: crop-calendar rows
resolve commodity through public.commodity_master.commodity_norm (the same
public.fpi_norm() Phase 1 used — e.g. 'Ragi (Finger Millet)' ->
'ragi(finger millet)'), festivals resolve state through public.state_master,
and the neighbour graph is built from public.mandi_master geometry. Names a
seed cannot resolve are reported as skipped and simply leave the calendar
flags FALSE / geometry features NULL — never a guessed mapping.
"""

import datetime as _dt

from . import spec

# Crop calendar seed. Months are 1-12 arrays; wrap-around is safe because
# membership is tested with = ANY(months). state_id NULL = national default;
# a state-specific row overrides it for that state. Ported from the legacy
# scripts/sql/001_create_market_intel_schema.sql crop_seasons (sowing
# windows Kharif Jun-Sep / Rabi Oct-Feb etc.) with harvest months derived
# as sowing + ~3 months and marketing as harvest (+ storage carry for
# onion/potato). peak_months is the peak ARRIVAL/supply window: the harvest
# window trimmed where storage or marketing carry supply beyond it. Seed
# data for feature engineering only — advisory per AGENTS.md rule 1; verify
# per district before any user-facing display.
CROP_CALENDAR_SEED = [
    # (commodity, state, season, sowing, harvest, marketing, peak, notes)
    ("Tomato", None, "Kharif", [6, 7, 8, 9], [9, 10, 11, 12], [9, 10, 11, 12, 1],
     [9, 10, 11, 12],
     "Ported from legacy crop_seasons (Kharif sowing Jun-Sep); harvest ~3 months after sowing."),
    ("Tomato", None, "Rabi", [10, 11, 12, 1, 2], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 6],
     [1, 2, 3],
     "Ported from legacy crop_seasons (Rabi sowing Oct-Feb); harvest ~3 months after sowing."),
    ("Tomato", "Karnataka", "Kharif", [7, 8, 9], [10, 11, 12], [10, 11, 12, 1],
     [10, 11, 12],
     "State-aware extension: KA transplant Jul-Sep, harvest Oct-Dec."),
    ("Tomato", "Karnataka", "Rabi", [10, 11, 12, 1], [1, 2, 3, 4], [1, 2, 3, 4, 5],
     [1, 2],
     "State-aware extension: KA Rabi crop."),
    ("Ragi (Finger Millet)", None, "Kharif", [5, 6, 7], [9, 10, 11], [9, 10, 11, 12],
     [9, 10, 11],
     "National default: ragi sown with monsoon onset, harvested Sep-Nov."),
    ("Ragi (Finger Millet)", "Karnataka", "Kharif", [7, 8], [11, 12], [11, 12, 1],
     [11, 12],
     "State-aware extension: KA ragi sown Jul-Aug, harvested Nov-Dec."),
    ("Onion", None, "Kharif", [6, 7, 8, 9], [11, 12], [11, 12, 1, 2],
     [11, 12],
     "Ported from legacy crop_seasons; late-Kharif onion harvested Nov-Dec."),
    ("Onion", None, "Rabi", [10, 11, 12, 1], [3, 4, 5], [3, 4, 5, 6, 7],
     [3, 4, 5],
     "Ported from legacy crop_seasons; Rabi onion harvested Mar-Apr, storage carries marketing."),
    ("Potato", None, "Rabi", [10, 11, 12], [12, 1, 2, 3], [12, 1, 2, 3, 4, 5, 6, 7, 8],
     [12, 1, 2, 3],
     "Ported from legacy crop_seasons; cold-storage release extends marketing into summer."),
]

# Festival calendar seed, 2020-2027. National + state-specific. Variable-date
# festivals are seeded with their widely published dates (±1 day tolerance is
# acceptable for the +/-3-day flag windows); fixed-date festivals are exact.
# Seed data for feature engineering only — verify before user-facing display.
_NATIONAL = {
    "New Year's Day": {y: (_dt.date(y, 1, 1),) for y in range(2020, 2028)},
    "Republic Day": {y: (_dt.date(y, 1, 26),) for y in range(2020, 2028)},
    "Holi": {2020: (_dt.date(2020, 3, 10),), 2021: (_dt.date(2021, 3, 29),),
             2022: (_dt.date(2022, 3, 18),), 2023: (_dt.date(2023, 3, 8),),
             2024: (_dt.date(2024, 3, 25),), 2025: (_dt.date(2025, 3, 14),),
             2026: (_dt.date(2026, 3, 4),), 2027: (_dt.date(2027, 3, 23),)},
    "Good Friday": {y: (_dt.date(y, 4, d),) for y, d in
                    {2020: 10, 2021: 2, 2022: 15, 2023: 7, 2024: 29,
                     2025: 18, 2026: 3, 2027: 26}.items()},
    "Eid al-Fitr": {2020: (_dt.date(2020, 5, 24),), 2021: (_dt.date(2021, 5, 13),),
                    2022: (_dt.date(2022, 5, 3),), 2023: (_dt.date(2023, 4, 22),),
                    2024: (_dt.date(2024, 4, 11),), 2025: (_dt.date(2025, 3, 31),),
                    2026: (_dt.date(2026, 3, 20),), 2027: (_dt.date(2027, 3, 10),)},
    "Bakrid (Eid al-Adha)": {2020: (_dt.date(2020, 8, 1),), 2021: (_dt.date(2021, 7, 21),),
                             2022: (_dt.date(2022, 7, 10),), 2023: (_dt.date(2023, 6, 29),),
                             2024: (_dt.date(2024, 6, 17),), 2025: (_dt.date(2025, 6, 7),),
                             2026: (_dt.date(2026, 5, 28),), 2027: (_dt.date(2027, 5, 17),)},
    "Independence Day": {y: (_dt.date(y, 8, 15),) for y in range(2020, 2028)},
    "Raksha Bandhan": {2020: (_dt.date(2020, 8, 3),), 2021: (_dt.date(2021, 8, 22),),
                       2022: (_dt.date(2022, 8, 11),), 2023: (_dt.date(2023, 8, 30),),
                       2024: (_dt.date(2024, 8, 19),), 2025: (_dt.date(2025, 8, 9),),
                       2026: (_dt.date(2026, 8, 28),), 2027: (_dt.date(2027, 8, 17),)},
    "Janmashtami": {2020: (_dt.date(2020, 8, 11),), 2021: (_dt.date(2021, 8, 30),),
                    2022: (_dt.date(2022, 8, 18),), 2023: (_dt.date(2023, 9, 6),),
                    2024: (_dt.date(2024, 8, 26),), 2025: (_dt.date(2025, 8, 16),),
                    2026: (_dt.date(2026, 9, 4),), 2027: (_dt.date(2027, 8, 24),)},
    "Gandhi Jayanti": {y: (_dt.date(y, 10, 2),) for y in range(2020, 2028)},
    "Navratri begins": {2020: (_dt.date(2020, 10, 17),), 2021: (_dt.date(2021, 10, 7),),
                        2022: (_dt.date(2022, 9, 26),), 2023: (_dt.date(2023, 10, 15),),
                        2024: (_dt.date(2024, 10, 3),), 2025: (_dt.date(2025, 9, 22),),
                        2026: (_dt.date(2026, 10, 11),), 2027: (_dt.date(2027, 10, 1),)},
    "Dussehra": {2020: (_dt.date(2020, 10, 25),), 2021: (_dt.date(2021, 10, 15),),
                 2022: (_dt.date(2022, 10, 5),), 2023: (_dt.date(2023, 10, 24),),
                 2024: (_dt.date(2024, 10, 12),), 2025: (_dt.date(2025, 10, 2),),
                 2026: (_dt.date(2026, 10, 20),), 2027: (_dt.date(2027, 10, 9),)},
    "Diwali": {2020: (_dt.date(2020, 11, 14),), 2021: (_dt.date(2021, 11, 4),),
               2022: (_dt.date(2022, 10, 24),), 2023: (_dt.date(2023, 11, 12),),
               2024: (_dt.date(2024, 11, 1),), 2025: (_dt.date(2025, 10, 20),),
               2026: (_dt.date(2026, 11, 8),), 2027: (_dt.date(2027, 10, 28),)},
    "Guru Nanak Jayanti": {2020: (_dt.date(2020, 11, 30),), 2021: (_dt.date(2021, 11, 19),),
                           2022: (_dt.date(2022, 11, 8),), 2023: (_dt.date(2023, 11, 27),),
                           2024: (_dt.date(2024, 11, 15),), 2025: (_dt.date(2025, 11, 5),),
                           2026: (_dt.date(2026, 11, 24),), 2027: (_dt.date(2027, 11, 14),)},
    "Christmas": {y: (_dt.date(y, 12, 25),) for y in range(2020, 2028)},
}

_STATE_FESTIVALS = {
    # state_name -> {festival: {year: dates}}
    "Tamil Nadu": {
        "Pongal": {y: (_dt.date(y, 1, 14),) for y in range(2020, 2028)},
        "Mattu Pongal": {y: (_dt.date(y, 1, 15),) for y in range(2020, 2028)},
        "Kanum Pongal": {y: (_dt.date(y, 1, 16),) for y in range(2020, 2028)},
    },
    "Kerala": {
        "Onam (Thiruvonam)": {2020: (_dt.date(2020, 8, 31),), 2021: (_dt.date(2021, 8, 21),),
                              2022: (_dt.date(2022, 9, 8),), 2023: (_dt.date(2023, 8, 29),),
                              2024: (_dt.date(2024, 9, 15),), 2025: (_dt.date(2025, 9, 5),),
                              2026: (_dt.date(2026, 8, 26),), 2027: (_dt.date(2027, 9, 14),)},
    },
    "Karnataka": {
        "Ugadi": {2020: (_dt.date(2020, 3, 25),), 2021: (_dt.date(2021, 4, 12),),
                  2022: (_dt.date(2022, 4, 2),), 2023: (_dt.date(2023, 3, 22),),
                  2024: (_dt.date(2024, 4, 9),), 2025: (_dt.date(2025, 3, 30),),
                  2026: (_dt.date(2026, 3, 19),), 2027: (_dt.date(2027, 4, 7),)},
    },
    "Punjab": {
        "Baisakhi": {y: (_dt.date(y, 4, 14),) for y in range(2020, 2028)},
    },
    "Maharashtra": {
        "Ganesh Chaturthi": {2020: (_dt.date(2020, 8, 22),), 2021: (_dt.date(2021, 9, 10),),
                             2022: (_dt.date(2022, 8, 31),), 2023: (_dt.date(2023, 9, 19),),
                             2024: (_dt.date(2024, 9, 7),), 2025: (_dt.date(2025, 8, 27),),
                             2026: (_dt.date(2026, 9, 14),), 2027: (_dt.date(2027, 9, 4),)},
    },
    "West Bengal": {
        # Durga Puja Vijayadashami = Dussehra date
        "Durga Puja (Vijayadashami)": {y: (_dt.date(y, 10, d),) for y, d in
                                       {2020: 25, 2021: 15, 2022: 5, 2023: 24,
                                        2024: 12, 2025: 2, 2026: 20, 2027: 9}.items()},
    },
    "Bihar": {
        # Chhath begins 6 days after Diwali
        "Chhath Puja": {2020: (_dt.date(2020, 11, 20),), 2021: (_dt.date(2021, 11, 10),),
                        2022: (_dt.date(2022, 10, 30),), 2023: (_dt.date(2023, 11, 19),),
                        2024: (_dt.date(2024, 11, 7),), 2025: (_dt.date(2025, 10, 28),),
                        2026: (_dt.date(2026, 11, 14),), 2027: (_dt.date(2027, 11, 3),)},
    },
    "Gujarat": {
        # Navratri garba season is covered by the national Navratri row.
        "Navratri (Gujarat)": {y: (_dt.date(y, 10, d),) for y, d in
                               {2020: 17, 2021: 7, 2022: 26, 2023: 15,
                                2024: 3, 2025: 22, 2026: 11, 2027: 1}.items()},
    },
    "Assam": {
        "Bohag Bihu": {y: (_dt.date(y, 4, 14),) for y in range(2020, 2028)},
        "Magh Bihu": {y: (_dt.date(y, 1, 15),) for y in range(2020, 2028)},
    },
}


def _state_id(conn, state_name):
    row = conn.execute(
        "SELECT state_id FROM public.state_master WHERE state_name = %s", (state_name,),
    ).fetchone()
    return row[0] if row else None


def seed_crop_calendar(conn) -> dict:
    rows = 0
    skipped = []
    for commodity, state, season, sowing, harvest, marketing, peak, notes in CROP_CALENDAR_SEED:
        # resolve through the Phase 1 masters with the SAME fpi_norm Phase 1
        # used to build commodity_norm (e.g. 'Ragi (Finger Millet)' ->
        # 'ragi(finger millet)')
        cid = conn.execute(
            """SELECT commodity_id FROM public.commodity_master
               WHERE commodity_norm = public.fpi_norm(%s)""",
            (commodity,),
        ).fetchone()
        if cid is None:
            skipped.append(f"{commodity}: no commodity_master row")
            continue
        sid = None
        if state is not None:
            sid = _state_id(conn, state)
            if sid is None:
                skipped.append(f"{commodity}/{state}: no state_master row")
                continue
        conn.execute(
            """INSERT INTO features.crop_calendar
                 (commodity_id, state_id, season, sowing_months, harvest_months,
                  marketing_months, peak_months, notes, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
               ON CONFLICT (commodity_id, state_id, season) DO UPDATE
                 SET sowing_months = EXCLUDED.sowing_months,
                     harvest_months = EXCLUDED.harvest_months,
                     marketing_months = EXCLUDED.marketing_months,
                     peak_months = EXCLUDED.peak_months,
                     notes = EXCLUDED.notes, updated_at = now()""",
            (cid[0], sid, season, sowing, harvest, marketing, peak, notes),
        )
        rows += 1
    return {"crop_rows": rows, "crop_skipped": skipped}


def seed_festival_calendar(conn) -> dict:
    rows = []
    for festival, by_year in _NATIONAL.items():
        for year, dates in by_year.items():
            for d in dates:
                rows.append((d, festival, "national", None))
    for state_name, by_festival in _STATE_FESTIVALS.items():
        sid = _state_id(conn, state_name)
        if sid is None:
            continue
        for festival, by_year in by_festival.items():
            for year, dates in by_year.items():
                for d in dates:
                    rows.append((d, festival, "state", sid))
    for d, festival, scope, sid in rows:
        conn.execute(
            """INSERT INTO features.festival_calendar (fest_date, festival, scope, state_id, updated_at)
               VALUES (%s, %s, %s, %s, now())
               ON CONFLICT (fest_date, festival, scope, state_id) DO UPDATE
                 SET updated_at = now()""",
            (d, festival, scope, sid),
        )
    return {"festival_rows": len(rows)}


def seed_neighbours(conn, k: int = spec.NEIGHBOUR_K,
                    max_km: float = spec.NEIGHBOUR_MAX_KM) -> dict:
    """k-NN mandi graph from mandi_master geometry (derived, rebuilt each run)."""
    conn.execute("TRUNCATE features.mandi_neighbours")
    conn.execute(
        """INSERT INTO features.mandi_neighbours (mandi_id, neighbour_id, distance_km, rank)
           SELECT mandi_id, neighbour_id, d_km, rank FROM (
             SELECT a.mandi_id, b.mandi_id AS neighbour_id,
                    6371.0 * acos(least(1.0, greatest(-1.0,
                        sin(radians(a.latitude)) * sin(radians(b.latitude))
                      + cos(radians(a.latitude)) * cos(radians(b.latitude))
                      * cos(radians(b.longitude - a.longitude))))) AS d_km,
                    row_number() OVER (PARTITION BY a.mandi_id
                                       ORDER BY 6371.0 * acos(least(1.0, greatest(-1.0,
                          sin(radians(a.latitude)) * sin(radians(b.latitude))
                        + cos(radians(a.latitude)) * cos(radians(b.latitude))
                        * cos(radians(b.longitude - a.longitude))))), b.mandi_id) AS rank
             FROM public.mandi_master a
             JOIN public.mandi_master b
               ON b.mandi_id <> a.mandi_id
              AND a.latitude IS NOT NULL AND a.longitude IS NOT NULL
              AND b.latitude IS NOT NULL AND b.longitude IS NOT NULL
              AND b.latitude BETWEEN a.latitude - 2.0 AND a.latitude + 2.0
              AND b.longitude BETWEEN a.longitude - 2.0 AND a.longitude + 2.0
           ) ranked
           WHERE rank <= %s AND d_km <= %s
           ON CONFLICT (mandi_id, neighbour_id) DO NOTHING""",
        (k, max_km),
    )
    n = conn.execute("SELECT count(*) FROM features.mandi_neighbours").fetchone()[0]
    return {"neighbour_edges": n}


def ensure_all(conn, refresh_neighbours: bool = True) -> dict:
    """Idempotently seed everything the build needs. Safe to re-run."""
    out = {}
    out.update(seed_crop_calendar(conn))
    out.update(seed_festival_calendar(conn))
    out.update(seed_neighbours(conn))
    return out
