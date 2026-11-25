-- FPI-003: held-out gate columns for model_selection.
-- Fresh installs get these from 003; this brings existing databases to the
-- same shape. Idempotent — safe to run again:
--   psql "$DATABASE_URL" -f db/init/004_gate_holdout.sql
ALTER TABLE model_selection ADD COLUMN IF NOT EXISTS holdout_mape numeric;
ALTER TABLE model_selection ADD COLUMN IF NOT EXISTS naive_mape numeric;
