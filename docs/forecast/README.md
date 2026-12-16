# Forecast documentation — CropFresh Future Price Intelligence

This directory is the source of truth for how forecasts are produced, scored,
and served. Everything an operator or reviewer needs to trust (or challenge)
an accuracy claim lives here.

| Document | What it covers |
|---|---|
| [evaluation_policy.md](evaluation_policy.md) | What MAPE means here, what may be claimed publicly, mandatory fields on every claim |
| [backtest_methodology.md](backtest_methodology.md) | Series definition, walk-forward CV, train/validation/test split, gate logic |
| [live_monitoring.md](live_monitoring.md) | Daily forecast-vs-actual evaluation, live vs backtest MAPE, dashboards |
| [deployment_runbook.md](deployment_runbook.md) | Starting the stack, health, manual runs, restore, rollback |
| [cloud-deployment-nirvana.md](cloud-deployment-nirvana.md) | Single-VM Nirvana Labs deploy: provisioning, hardening, PG18 restore, TLS, backups, monitoring, cost comparison |
| [data_quality_runbook.md](data_quality_runbook.md) | Gap detection, quality checks, alerts, the 2026 source gap |
| [model_registry.md](model_registry.md) | Registered models, versions, statuses, how a model is promoted |
| [known_limitations.md](known_limitations.md) | What this system cannot do (read before trusting a number) |
| [CHANGELOG.md](CHANGELOG.md) | Dated changes to the forecasting system |

**The one-line policy:** no headline accuracy number is published unless it
comes from a held-out test period that was never used for model selection,
hyperparameter tuning, or gate tuning — and every claim carries its evaluation
period, sample size, naive baseline, and model version.

**The data rule:** all data and all training use only the permanent CropFresh
database (full 2020–2026 archive, 2020-01-01 to today) — never any other
database, seed or fixture, and never a truncated training window.
