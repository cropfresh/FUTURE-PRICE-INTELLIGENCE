# Evaluation policy

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-12-16
**STATUS EVIDENCE:** 2026-12-16 — Data scope section added (one-database, 2020–2026 rule per AGENTS.md §6 rule 7); live psql check: mandi_prices 2020-01-01..2026-12-16, 31,861,955 rows.
**STATUS EVIDENCE:** implemented in `services/forecast/scripts/backtest.py` and `services/forecast/app/forecasting/engine.py`; see backtest_methodology.md for the verified run.

## Data scope

Every evaluation observation and every accuracy claim comes only from the
permanent CropFresh database (`postgres://cropfresh@127.0.0.1:5433/market_intel`,
full 2020–2026 archive: 2020-01-01 to the present). Never evaluate or train on
any other database, seed, fixture or truncated window.

## Definition

MAPE is the mean absolute percentage error:

    MAPE = mean( abs(actual - forecast) / abs(actual) ) * 100

computed over all (pair, date, horizon) evaluation observations in scope.
Observations where the actual price is 0 are excluded (division undefined);
the count of excluded rows is reported with the claim.

## Mandatory breakdowns

MAPE is reported separately for each of the following; a single blended
number is never the whole claim:

- all pairs
- gate-passing pairs (pairs that passed the production gate, see
  backtest_methodology.md)
- each forecast horizon: 1 day, 3 days, 7 days, 14 days, 30 days
- each commodity and each market (per-pair MAPE is in `model_selection.mape`)
- the naive baseline ("same as last observed price" — the random-walk
  forecast), on exactly the same observations as the model being judged

## Usefulness rule

A model is useful only if it beats the naive baseline on held-out data:
`model MAPE < naive MAPE` on the same test observations. A model that cannot
beat the naive baseline is reported as NOT_RECOMMENDED regardless of how low
its MAPE looks in isolation.

## Headline-claim rule

No headline accuracy number may be published unless it comes from a held-out
test set that was not used for model selection, hyperparameter tuning, or
gate selection. Validation-fold scores must be labelled as such wherever they
appear; they are selection evidence, not accuracy claims.

## Required fields on every public accuracy claim

1. evaluation period (dates)
2. number of pairs
3. number of observations
4. MAPE
5. naive MAPE
6. forecast horizon
7. data coverage (min/max arrival dates behind the test)
8. model version
9. date generated

A claim missing any field is incomplete and must not be published.

## Cross-validation

Time-series cross-validation with an expanding window: train strictly on the
past, validate on the next block, roll forward. The validation period selects
the model and gate threshold; the final test period is untouched until final
reporting. This matches standard forecasting practice (walk-forward /
rolling-origin evaluation).
