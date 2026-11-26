"""Name normalization and canonical mapping rules (Phase 1).

normalize_name() is mirrored exactly by the SQL function public.fpi_norm();
a test compares the two over the live raw vocabulary.
"""
import re
from collections import Counter

_WS = re.compile(r"\s+")
_PUNCT_REPEAT = re.compile(r"([\-,.])\1+")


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


# Raw state spellings that share one canonical state (verified against
# features.state_alias). Keys are normalize_name() values.
STATE_ALIASES = {
    "keralam": "Kerala",
    "uttrakhand": "Uttarakhand",
}


def canonical_state(raw):
    """Canonical display name for a raw state string."""
    if raw is None:
        return None
    return STATE_ALIASES.get(normalize_name(raw), str(raw).strip())


# Optional curated overrides: norm key -> canonical display name. Empty by
# default; norm grouping already merges the Ragi spellings.
COMMODITY_ALIAS_OVERRIDES = {}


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
