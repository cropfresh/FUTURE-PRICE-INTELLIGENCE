-- 013 — canonical store schema bootstrap (Phase 1).
--
-- Brings a live database up to the shape db/init/009-011 describe, then adds
-- the Phase 1 consolidation columns those files do not carry.
--
-- Apply:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/013_canonical_store.up.sql
-- Rollback: db/migrations/013_canonical_store.down.sql
--
-- Do NOT wrap this file in a single transaction (psql -1): keep it
-- statement-at-a-time so a failure leaves the earlier, idempotent statements
-- applied. 009-011 use IF NOT EXISTS / CREATE OR REPLACE throughout, so
-- re-running this file is a no-op.
--
-- Deltas over 009-011:
--   * public.commodity_master.canonical_name — generated from commodity_name so
--     the two can never drift; every writer keeps using commodity_name.
--   * public.commodity_master.is_active      — curation/production flag.
--   * public.commodity_alias.match_rule      — how the raw spelling was mapped.
--   * index on public.commodity_alias(commodity_id) for the alias -> master join.
--
-- Deliberately NOT created: features.dim_commodity / dim_state / dim_district /
-- dim_mandi, features.commodity_alias, features.state_alias. Those are the v1
-- (008) layout that 010 drops on purpose: the v2 build inserts
-- public.mandi_master ids, which violate the v1 dim_mandi FK. The live v2 code
-- (features/build.py, features/calendar_seed.py) reads public.*_master.

\set ON_ERROR_STOP on

\ir ../init/009_phase1_data_foundation.sql
\ir ../init/010_phase2_feature_pipeline.sql
\ir ../init/011_phase3_baselines.sql

-- ------------------------------------------------------------------
-- Phase 1 deltas
-- ------------------------------------------------------------------

ALTER TABLE public.commodity_master
    ADD COLUMN IF NOT EXISTS canonical_name text
        GENERATED ALWAYS AS (commodity_name) STORED;

ALTER TABLE public.commodity_master
    ADD COLUMN IF NOT EXISTS is_active boolean NOT NULL DEFAULT true;

ALTER TABLE public.commodity_alias
    ADD COLUMN IF NOT EXISTS match_rule text NOT NULL DEFAULT 'manual';

ALTER TABLE public.commodity_alias
    DROP CONSTRAINT IF EXISTS commodity_alias_match_rule_check;
ALTER TABLE public.commodity_alias
    ADD CONSTRAINT commodity_alias_match_rule_check
        CHECK (match_rule IN ('exact', 'normalized', 'manual'));

CREATE INDEX IF NOT EXISTS idx_commodity_alias_commodity_id
    ON public.commodity_alias (commodity_id);

CREATE INDEX IF NOT EXISTS idx_mandi_master_state_district
    ON public.mandi_master (state_id, district_id);
