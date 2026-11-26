-- Run log for the manual daily collect (scripts/daily_collect.sh).
-- One row per run: what window it tried to fetch and what it stored.
CREATE SCHEMA IF NOT EXISTS market_intel;

CREATE TABLE IF NOT EXISTS market_intel.daily_import_log (
    run_id                 bigserial PRIMARY KEY,
    started_at             timestamptz NOT NULL DEFAULT now(),
    finished_at            timestamptz,
    date_from              date,
    date_to                date,
    rows_fetched           bigint,
    rows_inserted          bigint,
    rows_skipped_duplicate bigint,
    status                 text NOT NULL,
    error_message          text
);

-- Resume state so an interrupted run continues instead of starting over.
CREATE TABLE IF NOT EXISTS market_intel.daily_import_state (
    phase         text NOT NULL,          -- 'feed' | 'parquet' | 'consolidate'
    unit          text NOT NULL,          -- 'feed' or the parquet year
    range_start   date NOT NULL,
    range_end     date NOT NULL,
    rows_fetched  bigint NOT NULL DEFAULT 0,
    rows_inserted bigint NOT NULL DEFAULT 0,
    rows_updated  bigint NOT NULL DEFAULT 0,
    status        text NOT NULL,          -- 'done' | 'failed'
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (phase, unit, range_start, range_end)
);
