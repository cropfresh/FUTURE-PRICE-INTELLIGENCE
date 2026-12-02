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
