---
tracker_id: ""
id: 1
type: story
title: "Every scored forecast carries its error, bias, direction and bucket"
parent: "epic-data-truth"
covers: ["REQ-01", "REQ-02", "REQ-03"]
okrs: ["OKR-2"]
invariants: ["INV-5", "INV-9"]
context: ["services/forecast/lab/eval_forensics.py", "db/migrations/025_evaluation_integrity_repair.up.sql", "services/forecast/app/forecasting/engine.py"]
after: []
assignee: ""
refined: true
hitl: true
risk: high
---

# Every scored forecast carries its error, bias, direction and bucket

## Description

The scoring job writes percent error, signed bias, directional outcome and lead-days bucket onto every scored forecast, and re-derives them for any row missing one. A person approves the repair write against the live table before it runs, per the standing write policy.

## Requirements

- **REQ-01 — Persist the four fields:** WHEN the evaluation job scores a forecast against its observed price, the job shall persist percent error, signed bias, direction and bucket on the row.
- **REQ-01 — Signed bias:** WHEN the job computes bias, the job shall store the signed difference of actual minus predicted and its percentage form.
- **REQ-01 — Horizon bucket from true lead:** WHEN the job assigns a horizon bucket, the job shall derive it from arrival date minus origin date, not the requested horizon.
- **REQ-01 — One row per key:** WHEN two scoring passes cover the same forecast and arrival date, the job shall leave exactly one evaluation row for that key.
- **REQ-02 — Backfill the residue:** IF a scored forecast lacks error metrics, THEN the platform shall backfill them from observed prices before the accuracy figure is published.
- **REQ-02 — Unscorable stays unscored:** IF no observed price exists, THEN the platform shall leave the forecast unscored and count it as unscored, never as zero error.
- **REQ-03 — Name the cause:** WHEN a live error figure diverges from its backtest bucket, the platform shall publish a reproducible diagnostic naming the measured cause.
- **REQ-03 — Reproducible by query:** WHEN the diagnostic names a cause, it shall print the query that reproduces it from stored data.
- **REQ-03 (OKR-2) — Measure field population:** WHEN the daily run finishes, the platform shall record the share of scored rows carrying all four fields.

## Invariants & Boundaries

- Binding invariants: `INV-5` (as-of honesty — each evaluation row states the arrival date it was scored against), `INV-9` (the backfill's memory and planner settings apply to that step only)
- Must not change: the settlement, commission and margin logic — price intelligence stays advisory and never writes to payment tables.
- Must not change: accuracy figures already published for horizons where the fields are complete; this story fills gaps, it does not restate history.
- Standing write policy: the backfill runs as a dry run until the user approves the write in writing.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-01 | A scored forecast with a known observed price | Row holds percent error, signed bias, direction and bucket; bias sign matches actual minus predicted | `pytest services/forecast/tests/test_accuracy_gates.py -k EvaluationLeadAndBias` |
| REQ-01 | A forecast whose requested horizon differs from the arrival-date lead | Bucket follows the true lead, not the requested horizon | `services/forecast/lab/eval_forensics.py` bucket comparison |
| REQ-01 | Two scoring passes over the same forecast and arrival date | One evaluation row for that key | Unique-index conflict query on `forecast_evaluations` |
| REQ-02 | A row with a NULL percent error and an observed price present | Percent error and direction re-derived; row no longer NULL | Backfill dry run via `eval_forensics.py` |
| REQ-02 | A forecast with no observed price | Forecast stays unscored and is counted as unscored | Negative test in `test_accuracy_gates.py` |
| REQ-03 | Live MAPE 18.70 % against a 4.73–9.62 % backtest band | Diagnostic names the cause and prints the reproducing query | `logs/diagnose_live_accuracy_20261214.log` reproduced from `eval_forensics.py` |

Verify: run `services/forecast/lab/eval_forensics.py` against the live database and confirm it prints the four-field population share, the residual NULL count and the named divergence cause — no write occurs without `--apply` and an explicit approval.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-data-truth/epic-data-truth.md, section Requirements (REQ-01–REQ-03)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase A, §8 D2
- architecture — db/migrations/025_evaluation_integrity_repair.up.sql
- monitoring — docs/forecast/live_monitoring.md, evaluation integrity
- forensics — services/forecast/lab/eval_forensics.py
