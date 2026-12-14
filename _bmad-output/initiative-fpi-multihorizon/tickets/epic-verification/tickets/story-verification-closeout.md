---
tracker_id: ""
id: 1
type: story
title: "One recorded run proves every phase, closes with a report, and leaves no debris"
parent: "epic-verification"
covers: ["REQ-41", "REQ-42", "REQ-43"]
okrs: ["OKR-1", "OKR-5"]
invariants: ["INV-7", "INV-8"]
context: ["_bmad-output/initiative-fpi-multihorizon/api-contract.md", "_bmad-output/initiative-fpi-multihorizon/model-portfolio.md", "docs/forecast/live_monitoring.md"]
after: []
assignee: ""
refined: true
hitl: true
risk: medium
---

# One recorded run proves every phase, closes with a report, and leaves no debris

## Description

A single recorded run shows the leakage, API-contract, unit and walk-forward checks passing for every phase; the closeout report states dataset counts, the model-by-horizon benchmark and the status of each documented endpoint; and the datasets and session carry no test-debris rows and no orphaned processes. A person accepts the report as the initiative's closure.

## Requirements

- **REQ-41 — Cover every check family:** WHEN the suite runs, the suite shall cover leakage, API-contract, unit and walk-forward backtest behaviour for every phase.
- **REQ-41 — Cover every phase:** WHEN the suite runs, every phase of the rede shall have at least one check exercising its outcome.
- **REQ-42 — State the counts:** WHEN the closeout report is written, the report shall state the dataset counts.
- **REQ-42 — State the benchmark:** WHEN the closeout report is written, the report shall state a model-by-horizon benchmark table.
- **REQ-42 — State the endpoints:** WHEN the closeout report is written, the report shall state each documented endpoint's verified status.
- **REQ-42 — State what remains:** WHEN the closeout report is written, the report shall list the remaining operational items.
- **REQ-42 (OKR-1) — Reproduce the table:** WHEN a reviewer re-runs the benchmark query, the report's table shall be reproducible from stored data.
- **REQ-42 (OKR-5) — Record endpoint status:** WHEN the report is written, each documented endpoint's status and latency shall come from a check run in the same session.
- **REQ-43 — No debris rows:** WHEN the run finishes, the datasets shall carry no `ZZTest*` or `ZZFeatureDistrict*` rows.
- **REQ-43 — No orphaned processes:** WHEN the run finishes, the session shall carry no orphaned background processes.
- **REQ-43 (INV-7) — No secret printed:** WHEN the run's outputs are reviewed, no credential value shall appear in them.

## Invariants & Boundaries

- Binding invariants: `INV-7` (credentials from environment configuration, never printed or committed), `INV-8` (test rows and processes removed before the session ends)
- Must not change: the three pre-existing suite failures are named in the report, not fixed here and not hidden by a skip or an exclusion.
- Must not change: the report is written from the run it names — no figure is carried over from an earlier session's output.
- Standing write policy: a person accepts the report as the initiative's closure; the run itself is automated.

## Verification

| Case / ID | Input / Condition | Expected Observable Output | Check Method |
| --- | --- | --- | --- |
| REQ-41 | The recorded run | Leakage, API-contract, unit and walk-forward checks all present and passing, per phase | `pytest services/forecast/tests -q` output |
| REQ-42 | The closeout report | Dataset counts, benchmark table, endpoint statuses and remaining items all present | Read the report against the run |
| REQ-42 (OKR-1) | The benchmark query re-run from the report | Same table as the report states | Re-run the named query |
| REQ-43 | A debris query over the datasets | Zero `ZZTest*` and `ZZFeatureDistrict*` rows | Debris count query, expected 0 |
| REQ-43 | The process table after the run | No orphaned background process from the run | Process check |
| REQ-43 (INV-7) | The run's outputs | No credential value present | Grep the run output for the secret's shape, not its value |

Verify: run the suite in one session and record the output, write the report from that output, run the debris query and confirm zero rows, and check the process table for orphans before accepting the report.

## References

- parent — _bmad-output/initiative-fpi-multihorizon/tickets/epic-verification/epic-verification.md, section Requirements (REQ-41–REQ-43)
- prd — _bmad-output/initiative-fpi-multihorizon/prd-multihorizon-forecasting.md, §4 Phase F, §5 measured baseline
- contract — _bmad-output/initiative-fpi-multihorizon/api-contract.md, documented endpoints
- model portfolio — _bmad-output/initiative-fpi-multihorizon/model-portfolio.md, benchmark protocol
