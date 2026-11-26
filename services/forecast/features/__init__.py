"""Phase 2 feature store: leakage-safe mandi price features.

Modules:
- spec.py          single source of feature definitions + leakage contract
- calendar_seed.py dims, aliases, crop/festival calendars, neighbour graph
- build.py         chunked SQL build into features.price_features
- metadata.py      features.feature_metadata writer

Public entry points: build.build(), calendar_seed.ensure_all(),
metadata.write_metadata(), spec.temporal_split().
"""

from . import build, calendar_seed, metadata, spec  # noqa: F401
