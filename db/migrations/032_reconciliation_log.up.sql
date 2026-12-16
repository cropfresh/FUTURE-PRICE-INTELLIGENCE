-- 032 — Story 1.4: reconciliation log for REQ-08.
--
-- One row per reconciliation run: the canonical row count and, per store
-- (data-quality mart, aggregate store, gap ledger), its count, the canonical
-- quantity it explains, the difference and whether it reconciles. The daily
-- job writes it; /admin/health reads the latest row — the health read must
-- not scan the 31.8M-row canonical store per request (contract §6).
--
-- Apply: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/032_reconciliation_log.up.sql
\set ON_ERROR_STOP on

CREATE TABLE IF NOT EXISTS market_intel.reconciliation_log (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at      timestamptz NOT NULL DEFAULT now(),
    all_reconciled  boolean NOT NULL,
    report          jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reconciliation_log_created
    ON market_intel.reconciliation_log (created_at DESC);
