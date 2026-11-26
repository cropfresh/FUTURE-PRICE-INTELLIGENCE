"""Populate mandi_geo with district-centroid coordinates.

Source: udit-001/india-maps-data (MIT) state GeoJSON files. Each district
feature's polygon centroid (average of ring vertices — fine at district
scale) becomes the coordinate for every mandi we hold in that district.

Unmatched districts are left out, so transport math is only ever computed on
real coordinates.

Usage: .venv/bin/python (from services/forecast) scripts/geocode.py
"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402

BASE = ("https://raw.githubusercontent.com/udit-001/india-maps-data/"
        "main/geojson/states/{slug}.geojson")

# state name in mandi data -> slug in the repo
STATE_SLUGS = {
    "andhra pradesh": "andhra-pradesh", "assam": "assam", "bihar": "bihar",
    "chhattisgarh": "chhattisgarh", "gujarat": "gujarat", "haryana": "haryana",
    "himachal pradesh": "himachal-pradesh", "jharkhand": "jharkhand",
    "karnataka": "karnataka", "kerala": "kerala",
    "madhya pradesh": "madhya-pradesh", "maharashtra": "maharashtra",
    "odisha": "odisha", "orissa": "odisha", "punjab": "punjab",
    "rajasthan": "rajasthan", "tamil nadu": "tamil-nadu", "telangana": "telangana",
    "uttar pradesh": "uttar-pradesh", "uttarakhand": "uttarakhand",
    "west bengal": "west-bengal", "delhi": "delhi", "goa": "goa",
    "manipur": "manipur", "meghalaya": "meghalaya", "mizoram": "mizoram",
    "nagaland": "nagaland", "sikkim": "sikkim", "tripura": "tripura",
    "jharkand": "jharkhand", "pondicherry": "puducherry", "puducherry": "puducherry",
    "chandigarh": "chandigarh", "uttaranchal": "uttarakhand",
}


def _norm(s: str) -> str:
    return (s or "").strip().lower().replace("&", "and").replace("  ", " ")


def _centroid(geom) -> tuple[float, float] | None:
    def ring_centroid(coords):
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        return (sum(xs) / len(xs), sum(ys) / len(ys))
    if geom["type"] == "Polygon":
        return ring_centroid(geom["coordinates"][0])
    if geom["type"] == "MultiPolygon":
        pts = [ring_centroid(p[0]) for p in geom["coordinates"]]
        return (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
    return None


def _latlon(geom):
    """GeoJSON coordinates are (x=lon, y=lat); return (lat, lon)."""
    c = _centroid(geom)
    return None if c is None else (c[1], c[0])


def fetch_district_index() -> dict:
    idx = {}
    cache = os.path.join(os.path.dirname(__file__), "_district_cache.json")
    if os.path.exists(cache):
        with open(cache) as f:
            return {tuple(k.split("|", 1)): tuple(v) for k, v in json.load(f).items()}
    for state, slug in STATE_SLUGS.items():
        try:
            with urllib.request.urlopen(BASE.format(slug=slug), timeout=30) as resp:
                gj = json.load(resp)
        except Exception as e:
            print(f"warn: {slug}: {e}", file=sys.stderr)
            continue
        for feat in gj.get("features", []):
            props = feat.get("properties", {})
            name = (props.get("district") or props.get("DISTRICT")
                    or props.get("dtname") or props.get("name"))
            cent = _latlon(feat.get("geometry") or {})
            if name and cent:
                idx[(_norm(state), _norm(name))] = (round(cent[0], 5), round(cent[1], 5))
    with open(cache, "w") as f:
        json.dump({f"{k[0]}|{k[1]}": v for k, v in idx.items()}, f)
    return idx


def run() -> dict:
    idx = fetch_district_index()
    # state -> {district_norm: (lat, lon)} for fuzzy fallback
    by_state: dict[str, dict] = {}
    for (st, dist), coord in idx.items():
        by_state.setdefault(st, {})[dist] = coord
    with connect() as conn, conn.cursor() as cur:
        cur.execute("""SELECT DISTINCT mandi AS mandi, state AS state,
                       district AS district FROM mandi_prices
                       WHERE district IS NOT NULL AND district <> ''""")
        triples = cur.fetchall()
        matched = fuzzy = unmatched = 0
        for mandi, state, district in triples:
            st = _norm(state)
            dist = _norm(district)
            hit = idx.get((st, dist))
            matched_on = "district"
            if not hit:
                # Fuzzy fallback: closest district name within the same state.
                import difflib
                close = difflib.get_close_matches(dist, by_state.get(st, {}), n=1, cutoff=0.85)
                if close:
                    hit = by_state[st][close[0]]
                    matched_on = "fuzzy-district"
            if not hit:
                unmatched += 1
                continue
            lat, lon = hit
            cur.execute(
                """INSERT INTO mandi_geo (mandi, state, district, lat, lon, matched_on)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (mandi) DO UPDATE SET
                     lat = EXCLUDED.lat, lon = EXCLUDED.lon,
                     state = EXCLUDED.state, district = EXCLUDED.district,
                     matched_on = EXCLUDED.matched_on, matched_at = now()""",
                (mandi, state, district, lat, lon, matched_on),
            )
            if matched_on == "fuzzy-district":
                fuzzy += 1
            else:
                matched += 1
    return {"districts_indexed": len(idx), "mandi_triples": len(triples),
            "matched": matched, "fuzzy_matched": fuzzy, "unmatched": unmatched}


if __name__ == "__main__":
    print(run())
