-- Live monitoring (forecast-overhaul step 9).
-- forecast_actuals: one row per (forecast run, actual arrival) evaluated.
-- Never overwrites: every evaluation is appended so accuracy history is
-- auditable. Idempotent — safe to run again.
CREATE TABLE IF NOT EXISTS forecast_actuals (
    id                  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity           text        NOT NULL,
    mandi               text        NOT NULL,
    forecast_for_date   date        NOT NULL,
    horizon_days        int         NOT NULL,
    model               text,
    model_version       text,
    forecast_price      numeric     NOT NULL,
    actual_price        numeric     NOT NULL,
    previous_close      numeric,
    abs_pct_error       numeric     NOT NULL,
    signed_pct_error    numeric     NOT NULL,
    direction_correct   boolean,
    evaluated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (commodity, mandi, forecast_for_date, horizon_days, model_version, forecast_price, evaluated_at)
);

CREATE INDEX IF NOT EXISTS idx_forecast_actuals_pair_date
    ON forecast_actuals (commodity, mandi, forecast_for_date);
