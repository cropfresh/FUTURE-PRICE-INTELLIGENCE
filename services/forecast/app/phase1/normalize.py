"""Name normalization and canonical mapping rules (Phase 1 + Phase 2).

normalize_name() is mirrored exactly by the SQL function public.fpi_norm();
a test compares the two over the live raw vocabulary. The canonical-* helpers
are mirrored by public.fpi_canonical_state / fpi_canonical_commodity /
fpi_canonical_location, which the market_intel.mandi_prices trigger calls on
every write.
"""
import re
from collections import Counter
from decimal import Decimal, InvalidOperation

_WS = re.compile(r"\s+")
_PUNCT_REPEAT = re.compile(r"([\-,.])\1+")
_SPACE_BEFORE_PAREN = re.compile(r"\s*\(")
_PAREN_OPEN_SPACE = re.compile(r"\(\s+")
_PAREN_CLOSE_SPACE = re.compile(r"\s+\)")


def normalize_name(raw):
    """Lower, trim, collapse whitespace, drop spaces beside parentheses,
    collapse repeated punctuation. 'Ragi (Finger Millet)' and
    'Ragi(Finger Millet)' both -> 'ragi(finger millet)'."""
    if raw is None:
        return ""
    s = _WS.sub(" ", str(raw).strip().lower())
    s = s.replace(" (", "(").replace("( ", "(")
    s = s.replace(" )", ")").replace(") ", ")")
    s = _PUNCT_REPEAT.sub(r"\1", s)
    return s.strip()


# Raw state spellings that share one canonical state (mirrors the curated
# 'manual'/'test_data' rows in public.state_alias; migration 017 seeds the
# same corrections on the SQL side). Keys are normalize_name() values.
STATE_ALIASES = {
    "keralam": "Kerala",
    "uttrakhand": "Uttarakhand",
    "chattisgarh": "Chhattisgarh",
    "nct of delhi": "Delhi",
    "delhi": "Delhi",
    "zzteststate": "ZZTestState",
}


def canonical_state(raw):
    """Canonical display name for a raw state string."""
    if raw is None:
        return None
    return STATE_ALIASES.get(normalize_name(raw), str(raw).strip())


# Optional curated overrides: norm key -> canonical display name. Empty by
# default; norm grouping already merges the Ragi spellings.
COMMODITY_ALIAS_OVERRIDES = {}


def canonical_commodity(raw, aliases=None):
    """Canonical spelling for a raw commodity name.

    aliases maps normalize_name(raw) -> canonical display name (the live
    commodity_alias + commodity_master vocabulary). Without aliases the spacing
    rule still applies, which is what keeps "Ragi(Finger Millet)" and
    "Ragi (Finger Millet)" in one series. Mirrors public.fpi_canonical_commodity.
    """
    if raw is None:
        return None
    s = _WS.sub(" ", str(raw).strip())
    if aliases:
        hit = aliases.get(normalize_name(s))
        if hit:
            return hit
    overridden = COMMODITY_ALIAS_OVERRIDES.get(normalize_name(s))
    if overridden:
        return overridden
    s = _SPACE_BEFORE_PAREN.sub(" (", s)
    s = _PAREN_OPEN_SPACE.sub("(", s)
    s = _PAREN_CLOSE_SPACE.sub(")", s)
    return s.strip()


def canonical_arrivals(value):
    """Arrivals in tonnes, missing as None.

    An unpopulated arrivals field arrives as 0, '' or None depending on the
    source; all three mean "not reported", never "zero tonnes arrived".
    """
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text in {"", "NA", "N/A", "-", "nan", "None"}:
        return None
    try:
        tonnes = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    return tonnes if tonnes > 0 else None


def load_alias_maps(conn):
    """Read the canonical vocabulary from the alias layer.

    Returns (state_map, commodity_map) keyed by normalize_name(), so ingestion
    writers map against the same masters the write-time trigger uses. On a
    database created before migration 017 the tables are absent and empty maps
    are returned: ingestion keeps working on the built-in rules alone.
    """
    import psycopg

    try:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT coalesce(ca.norm_key, public.fpi_norm(ca.raw_name)),
                          coalesce(cm.canonical_name, cm.commodity_name)
                     FROM public.commodity_alias ca
                     JOIN public.commodity_master cm
                       ON cm.commodity_id = ca.commodity_id"""
            )
            commodities = {k: v for k, v in cur.fetchall() if k and v}
            cur.execute("SELECT norm_key, state_name FROM public.state_alias")
            states = {k: v for k, v in cur.fetchall() if k and v}
    except psycopg.errors.UndefinedTable:
        conn.rollback()
        return {}, {}
    return states, commodities


def choose_canonical(variants):
    """Canonical display name = most frequent raw form; ties -> alphabetical.

    variants: iterable of (raw_name, count).
    """
    counts = Counter()
    for raw, cnt in variants:
        counts[str(raw).strip()] += int(cnt)
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def group_by_norm(raw_counts):
    """Group (raw_name, count) pairs by normalize_name(raw_name)."""
    groups = {}
    for raw, cnt in raw_counts:
        groups.setdefault(normalize_name(raw), []).append((raw, cnt))
    return groups
