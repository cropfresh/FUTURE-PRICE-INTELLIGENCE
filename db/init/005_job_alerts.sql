-- FPI-003: job alert log. The daily job and the ingest step record failures
-- here so operators can see an ingest outage even when the laptop/server
-- log is not being watched. Read with:  SELECT * FROM job_alerts ORDER BY id DESC LIMIT 20;
-- (also surfaced by GET /admin/health → recent_alerts)
CREATE TABLE IF NOT EXISTS job_alerts (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job        text        NOT NULL,
    severity   text        NOT NULL DEFAULT 'error',  -- 'error' | 'warning'
    message    text        NOT NULL,
    context    jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_job_alerts_created ON job_alerts (created_at DESC);
