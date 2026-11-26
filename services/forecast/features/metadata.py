"""Write features.feature_metadata from spec.FEATURE_SPECS (single source)."""

from . import spec


def write_metadata(conn, version: str = spec.FEATURE_VERSION) -> int:
    """Upsert one feature_metadata row per declared feature. Idempotent."""
    n = 0
    for f in spec.FEATURE_SPECS:
        conn.execute(
            """INSERT INTO features.feature_metadata
                 (feature_name, feature_group, dtype, definition, window_expr,
                  latest_input_date, null_policy, feature_version, updated_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
               ON CONFLICT (feature_name) DO UPDATE SET
                 feature_group = EXCLUDED.feature_group,
                 dtype = EXCLUDED.dtype,
                 definition = EXCLUDED.definition,
                 window_expr = EXCLUDED.window_expr,
                 latest_input_date = EXCLUDED.latest_input_date,
                 null_policy = EXCLUDED.null_policy,
                 feature_version = EXCLUDED.feature_version,
                 updated_at = now()""",
            (f["name"], f["group"], f["dtype"], f["definition"], f["window"],
             f["latest_input_date"], f["null_policy"], version),
        )
        n += 1
    return n


def write_metadata_for_run(conn, run_id: int, version: str = spec.FEATURE_VERSION) -> int:
    """Write metadata and stamp the run record with the feature count."""
    n = write_metadata(conn, version)
    conn.execute(
        """UPDATE features.feature_runs
           SET notes = coalesce(notes, '') || %s
           WHERE run_id = %s""",
        (f" | feature_metadata rows: {n}", run_id),
    )
    return n
