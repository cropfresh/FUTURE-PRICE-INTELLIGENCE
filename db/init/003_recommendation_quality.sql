-- Phase 4: recommendation quality — model selection, geocoding, logging.

-- Winning model per (commodity, mandi) series, chosen by the backtest harness
-- (expanding-window CV, MAPE). Backfilled by services/forecast/scripts/backtest.py.
CREATE TABLE IF NOT EXISTS model_selection (
    commodity   text        NOT NULL,
    mandi       text        NOT NULL,
    best_model  text        NOT NULL,
    mape        numeric     NOT NULL,      -- selection-fold MAPE (used to pick best_model)
    holdout_mape numeric,                  -- best model on the HELD-OUT final fold; NULL = untested
    naive_mape  numeric,                   -- seasonal-naive MAPE on the same held-out fold
    per_model   jsonb       NOT NULL DEFAULT '{}',
    folds       int         NOT NULL,
    n_obs       int         NOT NULL,
    tested_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (commodity, mandi)
);

-- District-centroid coordinates per mandi (transport-cost ranking).
CREATE TABLE IF NOT EXISTS mandi_geo (
    mandi        text PRIMARY KEY,
    state        text,
    district     text,
    lat          double precision NOT NULL,
    lon          double precision NOT NULL,
    matched_on   text NOT NULL DEFAULT 'district',   -- district | state-fallback
    matched_at   timestamptz NOT NULL DEFAULT now()
);

-- Daily snapshot of the ranked recommendation, scored next day for hit-rate.
CREATE TABLE IF NOT EXISTS recommendation_log (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity   text    NOT NULL,
    as_of       date    NOT NULL,
    rank        int     NOT NULL,
    mandi       text    NOT NULL,
    rank_price  numeric,
    payload     jsonb   NOT NULL DEFAULT '{}',
    logged_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (commodity, as_of, mandi)
);
CREATE INDEX IF NOT EXISTS ix_reco_log_commodity_date
    ON recommendation_log (commodity, as_of);
