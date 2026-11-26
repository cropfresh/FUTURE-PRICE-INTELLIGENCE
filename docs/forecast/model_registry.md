# Model registry

**STATUS:** APPROVED - implemented
**LAST UPDATED:** 2026-11-25
**STATUS EVIDENCE:** `public.model_registry` (db/init/006_honest_forecasting.sql); rows written by `scripts/backtest.py` on every run; query examples below.

The registry is the database table `public.model_registry`: one row per
(model_name, model_version) with full provenance.

Columns: model_name, model_version, training_period, validation_period,
test_period, hyperparameters (jsonb), features (jsonb), mape (validation),
naive_mape, status, created_at.

## Statuses

- `experimental` — evaluated, not proven to beat the naive baseline
- `validated` — beat the naive baseline on the held-out fold
- `production_candidate` — validated AND live monitoring ≥ 2 weeks clean
  (live_monitoring.md)
- `deprecated` — superseded or failing in live monitoring

A pair is served as VALIDATED only when its registered model is validated and
its holdout MAPE is inside the gate (backtest_methodology.md §Gate logic).

## Current registration

Per-pair winners are registered by every backtest run. After the 2026-11-25
run (see PLAN.md §accuracy for the numbers), typical winners:

| model | typical role |
|---|---|
| `moving_avg` | short-history pairs; robust, often beats naive |
| `ensemble` | average of the ladder; frequent winner on stable series |
| `holt_winters` | trend+seasonality pairs (statsmodels, MA fallback) |
| `lightgbm` | long-history pairs when installed |

## Queries

```sql
-- registry with scores
select model_name, model_version, status, mape, naive_mape
from model_registry order by created_at desc limit 20;

-- per-pair selection evidence
select commodity, mandi, best_model,
       round(mape::numeric, 4)         as validation_mape,
       round(holdout_mape::numeric, 4) as test_mape,
       round(naive_mape::numeric, 4)   as naive_test_mape
from model_selection order by tested_at desc;
```

## Promotion procedure

1. backtest run produces holdout + naive numbers (`scripts/backtest.py`)
2. if holdout < naive and holdout ≤ gate → registry status `validated`
3. run live for ≥ 2 weeks (`live_monitoring.md`) with clean degradation
   alerts → promote to `production_candidate` (update the registry row)
4. anything else stays `experimental` or moves to `deprecated`
