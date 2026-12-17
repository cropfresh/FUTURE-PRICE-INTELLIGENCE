-- Future Price Intelligence — Phase 3: baseline model backtests.
--
-- Stores rolling-origin walk-forward results for the four baseline models
-- (naive, seasonal_naive, ma7, ma30) so every later model can be judged
-- against them. Read-only inputs: public.daily_mandi_price_aggregates and
-- the Phase 1 masters; raw data in mandi_prices is never touched.
--
-- Approval contract (AGENTS.md rule: never deploy a model that does not
-- beat the required baselines): a (model, commodity, grain, horizon) row is
-- approved only when its MAE is strictly below BOTH naive and
-- seasonal_naive on the same paired eval points, with n_points >= 30.
--
-- Grain semantics: grain = 'state' rows carry mandi_id = 0 (series is the
-- daily mean of the reporting mandis' modal price); grain = 'mandi' rows
-- carry the real mandi_id, EXCEPT the pooled row mandi_id = 0 which scores
-- all mandi-grain points together. Decision rows in the leaderboard are
-- therefore grain = 'state' OR mandi_id = 0; other mandi rows are
-- drill-down detail.

CREATE SCHEMA IF NOT EXISTS backtests;

CREATE TABLE IF NOT EXISTS backtests.backtest_runs (
    run_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_tag         text        NOT NULL UNIQUE,
    model_version   text        NOT NULL,
    feature_version text        NOT NULL,
    git_sha         text,
    config          jsonb       NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS backtests.baseline_predictions (
    run_id        bigint NOT NULL REFERENCES backtests.backtest_runs ON DELETE CASCADE,
    model         text   NOT NULL,
    grain         text   NOT NULL CHECK (grain IN ('state', 'mandi')),
    commodity_id  integer NOT NULL REFERENCES public.commodity_master,
    state_id      integer NOT NULL REFERENCES public.state_master,
    district_id   integer NOT NULL DEFAULT 0,   -- 0 = state grain (district undefined)
    mandi_id      integer NOT NULL DEFAULT 0,   -- 0 = state grain / pooled mandi grain
    origin_date   date   NOT NULL,
    horizon_days  integer NOT NULL,
    target_date   date   NOT NULL,
    y_pred        double precision NOT NULL,
    y_actual      double precision NOT NULL,
    PRIMARY KEY (run_id, model, grain, commodity_id, state_id, mandi_id,
                 origin_date, horizon_days)
);

CREATE TABLE IF NOT EXISTS backtests.baseline_metrics (
    run_id               bigint NOT NULL REFERENCES backtests.backtest_runs ON DELETE CASCADE,
    model                text   NOT NULL,
    grain                text   NOT NULL CHECK (grain IN ('state', 'mandi')),
    commodity_id         integer NOT NULL REFERENCES public.commodity_master,
    state_id             integer NOT NULL REFERENCES public.state_master,
    mandi_id             integer NOT NULL DEFAULT 0,
    horizon_days         integer NOT NULL,
    n_folds              integer,
    n_points             integer,
    mae                  double precision,
    rmse                 double precision,
    wape                 double precision,   -- sum|err| / sum(actual); NULL when sum(actual)=0
    mase                 double precision,   -- MAE / mean one-step naive scale; NULL when scale=0
    rel_mae_naive        double precision,   -- own MAE / naive MAE on identical points
    rel_mae_seasonal     double precision,   -- own MAE / seasonal_naive MAE on identical points
    beats_naive          boolean NOT NULL DEFAULT false,
    beats_seasonal_naive boolean NOT NULL DEFAULT false,
    approved             boolean NOT NULL DEFAULT false,
    PRIMARY KEY (run_id, model, grain, commodity_id, state_id, mandi_id,
                 horizon_days)
);

-- Story 3.2 (REQ-23/24): served quantile bands and their parent reconciliation.
-- P50 is the point forecast; every row carries an ordered P10 <= P50 <= P90
-- band. reconciled records whether a parent-level row matched the sum of its
-- children within the stated tolerance; reconciliation keeps the report row
-- (parent name, both values, difference) so accuracy can separate reconciled
-- from unreconciled forecasts (model-portfolio.md section 5).
-- state_id / district_id / mandi_id use 0 as the "level not set" sentinel
-- (commodity parent: all three 0; district parent: mandi_id 0), so only
-- commodity_id carries a master foreign key.
CREATE TABLE IF NOT EXISTS backtests.horizon_forecasts (
    run_id         bigint NOT NULL REFERENCES backtests.backtest_runs ON DELETE CASCADE,
    commodity_id   integer NOT NULL REFERENCES public.commodity_master,
    state_id       integer NOT NULL DEFAULT 0,
    district_id    integer NOT NULL DEFAULT 0,
    mandi_id       integer NOT NULL DEFAULT 0,
    horizon_days   integer NOT NULL CHECK (horizon_days IN (7, 14, 30, 60, 90, 120, 180)),
    origin_date    date   NOT NULL,
    target_date    date   NOT NULL,
    p10            double precision NOT NULL,
    p50            double precision NOT NULL,
    p90            double precision NOT NULL,
    reconciled     boolean NOT NULL DEFAULT false,
    reconciliation jsonb,
    generated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, commodity_id, state_id, district_id, mandi_id,
                 origin_date, horizon_days),
    CHECK (p10 <= p50 AND p50 <= p90)
);

CREATE INDEX IF NOT EXISTS horizon_forecasts_run_idx
    ON backtests.horizon_forecasts (run_id, horizon_days, origin_date);

-- Story 3.3 (REQ-25/26): out-of-time champion registry, keyed like the served
-- band so coverage joins directly. fold_set and fold_errors are the evidence
-- the champion won on; baseline_served records REQ-26 baseline outcomes
-- (naive or seasonal_naive served because no candidate beat them).
CREATE TABLE IF NOT EXISTS backtests.horizon_champions (
    run_id          bigint NOT NULL REFERENCES backtests.backtest_runs ON DELETE CASCADE,
    commodity_id    integer NOT NULL REFERENCES public.commodity_master,
    state_id        integer NOT NULL DEFAULT 0,
    district_id     integer NOT NULL DEFAULT 0,
    mandi_id        integer NOT NULL DEFAULT 0,
    horizon_days    integer NOT NULL CHECK (horizon_days IN (7, 14, 30, 60, 90, 120, 180)),
    origin_date     date NOT NULL,
    champion        text NOT NULL CHECK (champion IN ('direct_lgbm', 'naive', 'seasonal_naive')),
    mape            double precision NOT NULL,
    naive_mape      double precision NOT NULL,
    fold_count      integer NOT NULL CHECK (fold_count > 0),
    fold_set        jsonb NOT NULL,
    n_obs           integer NOT NULL CHECK (n_obs > 0),
    fold_errors     jsonb NOT NULL DEFAULT '[]'::jsonb,
    baseline_served boolean NOT NULL DEFAULT false,
    reason          text NOT NULL,
    per_model       jsonb,
    selected_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, commodity_id, state_id, district_id, mandi_id,
                 origin_date, horizon_days)
);

CREATE INDEX IF NOT EXISTS horizon_champions_run_idx
    ON backtests.horizon_champions (run_id, horizon_days, origin_date);

CREATE OR REPLACE VIEW backtests.v_baseline_leaderboard AS
SELECT r.run_id,
       r.run_tag,
       r.model_version,
       r.created_at,
       m.model,
       m.grain,
       m.commodity_id,
       c.commodity_name,
       m.state_id,
       s.state_name,
       m.mandi_id,
       m.horizon_days,
       m.n_folds,
       m.n_points,
       m.mae,
       m.rmse,
       m.wape,
       m.mase,
       m.rel_mae_naive,
       m.rel_mae_seasonal,
       m.beats_naive,
       m.beats_seasonal_naive,
       m.approved,
       CASE WHEN m.approved THEN 'approve' ELSE 'reject' END AS verdict,
       rank() OVER (PARTITION BY m.run_id, m.grain, m.commodity_id, m.state_id,
                                m.mandi_id, m.horizon_days
                    ORDER BY m.mae) AS mae_rank
FROM backtests.baseline_metrics m
JOIN backtests.backtest_runs r USING (run_id)
JOIN public.commodity_master c USING (commodity_id)
JOIN public.state_master s USING (state_id);

COMMENT ON VIEW backtests.v_baseline_leaderboard IS
    'Per-run baseline leaderboard; decision rows are grain=''state'' or mandi_id=0 (pooled mandi grain), other mandi rows are drill-down.';
