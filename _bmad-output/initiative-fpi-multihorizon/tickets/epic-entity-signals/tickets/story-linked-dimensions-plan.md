---
title: 'Commodities and mandis become links carrying storability and a maximum eligible horizon'
type: feature
ticket: '1'
created: '2026-12-15'
status: built
baseline_revision: '0ab337f'
route: full
route_source: auto
risk: medium
review: quick
review_source: pinned
lenses_ran: []
review_loop_iteration: 0
followup_review_recommended: false
context:
  - _bmad-output/initiative-fpi-multihorizon/tickets/epic-entity-signals/tickets/story-linked-dimensions.md
  - db/migrations/024_entity_exogenous.up.sql
  - services/forecast/tests/test_features.py
warnings: []
deferred: []
---

<intent-contract>

## Intent

**Traces:** REQ-12, REQ-13, INV-2, OKR-1

**Problem:** Migration 024 (applied live 2026-12-14) already built most of this dimension layer, and the 2026-12-15 verification queries show REQ-12 is fully met — `commodity_entity` 368 rows, 0 without group, 0 without storability, 0 without `max_horizon_days`. REQ-13 is not: `geo_entity.district_name` is NULL on **all 6,618** mandis because 024's INSERT writes a literal `NULL` (line ~172: `SELECT a.market_id, a.state_name, NULL, a.raw_name, ...`) even though `public.mandi_geo.district` exists. The coordinates flag is correct — 5,172 `coordinated`, 1,446 `missing_coordinates`, flagged not dropped — so the remaining work is exactly the district link.

**Approach:** One idempotent dimension-repair migration (`033_geo_district_link.up.sql` + down): fill `geo_entity.district_name` per `market_id` from the district consensus of that market's canonical store rows (`market_intel.mandi_prices` grouped by `market_id` via `market_alias`), falling back to `public.mandi_geo.district` matched by the same normalized-name rule 024 uses for coordinates. Data-backed values only — a market with no district evidence anywhere stays NULL and keeps the honesty rule (missing stays NULL, never guessed). No dimension row is dropped or re-keyed; `market_id` is untouched.

**Write gate:** the UPDATE touches ~6,618 dimension rows — under the standing write policy it runs as a dry run first (counts of would-fill / stays-NULL), and `--apply` (the migration apply) happens only after the user approves in writing.

## Boundaries & Constraints

- INV-2: storability class and `max_horizon_days` are commodity properties fixed at dimension load — this change writes nothing to them (already complete).
- The horizon ceiling is data; the refusal that enforces it belongs to epic-horizon-policy (REQ-28) — out of scope here. Found during review (2026-12-15): no code outside the 024 migration references `storability`/`max_horizon_days` and no test exercises the refusal — the ceiling is data-only today, and this story leaves it so (the story's "enforced in selection, negative case in test_features.py" claim is not yet true; it becomes true with epic-horizon-policy).
- No mandi is dropped for missing coordinates; `geo_status` remains the flag (1,446 flagged today).
- Standing write policy: dimension update is a gated write; dry run until approved.
- AGENTS.md §6: farmer-facing reads unaffected (dimension tables only); no new cloud services; advisory-only pricing untouched.

## Verification

**Commands:**
- completeness: `SELECT count(*), count(*) FILTER (WHERE district_name IS NULL) FROM market_intel.geo_entity;` -- expected after apply: 6,618 total, 0 NULL district
- negative probe: `SELECT market_id, market_name FROM market_intel.geo_entity WHERE district_name IS NULL;` -- expected: only markets with no district evidence in either source, each still present (flagged, not dropped)
- `cd services/forecast && .venv/bin/python -m pytest tests/test_features.py -q` -- expected: no new failures (ceiling refusal negative case intact)
- full suite `cd services/forecast && .venv/bin/python -m pytest tests -q` -- expected: no new failures

**Results:** (2026-12-16 — dry-run verified, then **applied after the user's written approval**)
- `db/migrations/034_geo_district_link.up.sql` / `.down.sql` written (renumbered from 033 — see Change log).
- Rolled-back dry run of the final 034 up: `UPDATE 6618` (consensus), `UPDATE 0` (mandi_geo fallback unused); completeness `6618|0|6618` (total|stays_null|filled); negative probe list empty. Live table still 6,618 rows / 6,618 NULL after rollback.
- Idempotent: second run `UPDATE 0`; down restores 6,618 NULL (rolled-back tx).
- REQ-12 completeness re-checked live: `commodity_entity` 368 total, 0 missing group/storability/max_horizon_days.
- **Applied 2026-12-16** after the user's written approval: `psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -v ON_ERROR_STOP=1 -f db/migrations/034_geo_district_link.up.sql` completed (exit 0); live check `SELECT count(*), count(district_name), count(*) FILTER (WHERE district_name IS NULL), count(*) FILTER (WHERE btrim(district_name) = '') FROM market_intel.geo_entity` → `6618|6618|0|0`; post-apply `pytest tests/test_features.py -q` → 34 passed in 828.15s (exit 0).
- `pytest tests/test_features.py -q` (final code): **29 passed in 270.75s** (exit 0).
- Full suite `pytest tests -q`: NOT verified — no full-suite run completed for this change (an attempt was stopped during the slow canonicalization/backfill tests before any summary). The change is SQL-only and no test references migrations.

## Change log

- 2026-12-15 — plan written after live verification queries; scope narrowed to the REQ-13 district link (REQ-12 verified already met by 024).
- 2026-12-16 — frontmatter `status` fixed `planned` → `in-progress` (invalid token blocked the ticket list).
- 2026-12-16 — implemented as `034_geo_district_link.{up,down}.sql`, not the planned `033_...`: `033_backtests_accuracy_honest.{up,down}.sql` already exists in the tree (story 1.4, uncommitted). Scope and SQL are as planned.
- 2026-12-16 — **applied to the live DB** after the user's written approval: 034 up completed (exit 0); live completeness `6618|6618|0|0` (total|filled|NULL|blank).
- 2026-12-16 — review pass (inline; Quick lens subagent unavailable, see Review Triage Log) added `btrim()` on district names and re-verified the dry run; plan marked `built`.

</intent-contract>

## Implementation Notes

- Implemented as `db/migrations/034_geo_district_link.up.sql` and `db/migrations/034_geo_district_link.down.sql` (plan text says 033; see Change log). Follows the 032/033 style (`\set ON_ERROR_STOP on`, `BEGIN`/`COMMIT`, header comments, no `schema_migrations` ledger insert).
- Live DB facts (verified 2026-12-16, `postgres://cropfresh@127.0.0.1:5433/market_intel`): `geo_entity` 6,618 rows, all `district_name` NULL, 0 missing `state_name`; `geo_status` = 5,172 `coordinated`, 1,446 `missing_coordinates`; `mandi_prices` 31,861,955 rows; `market_alias` 7,887 rows with unique `(state_name, raw_name)`; `public.mandi_geo` 6,085 rows, 26 normalized names with >1 district.
- District votes: 431 market_ids have 2–3 distinct districts in `mandi_prices`; sampled conflicts are district renames (e.g. Chittor vs Annamayya, Nellore vs SPSR Nellore). Consensus takes the most-rows district, tie-break alphabetically.
- Dry run (rolled-back copy of the final 034 up, 2026-12-16): `UPDATE 6618` (consensus), `UPDATE 0` (fallback), `total 6618, stays_null 0, filled 6618`; live state after rollback still 6,618 NULL (not applied).
- Idempotency + down (rolled-back tx, 2026-12-16, pre-trim version; 0 whitespace-padded names live so the trim patch does not change these counts): up twice → `UPDATE 6618`, `UPDATE 0`, then `UPDATE 0`, `UPDATE 0`; down → `UPDATE 6618`, 6,618 NULL.
- Full suite (2026-12-16): NOT verified — the run was stopped during the slow canonicalization/backfill tests with no summary; only `tests/test_features.py` has a passing result for this change.
- **Applied 2026-12-16** after the user's written approval (2026-12-16) — `psql "postgres://cropfresh@127.0.0.1:5433/market_intel" -v ON_ERROR_STOP=1 -f db/migrations/034_geo_district_link.up.sql` (exit 0); live state: `geo_entity` 6,618 total / 6,618 filled / 0 NULL / 0 blank.

## Review Triage Log

Review lens: Quick (pinned). The `Agent` subagent tool is refused in this harness ("do the work directly"), so the lens could not be launched as a context-free subagent and `lenses_ran` stays `[]`. Per step-04's no-subagent fallback, the standalone Quick prompt with the plan, context files, `AGENTS.md` and the unified diff inlined (tracked changes since `0ab337f` + untracked project files; harness tooling dirs excluded) was written beside this plan as `story-linked-dimensions-plan-quick.md` for a human to run in a separate session and paste findings back. Meanwhile the review was done inline by the agent (inspection only) on that same diff.

- **Migration number mismatch** — plan Approach names `033_geo_district_link`; `033_backtests_accuracy_honest.{up,down}.sql` already exists (story 1.4, uncommitted). Verdict: high (real discrepancy). Route: patch docs (Change log + Implementation Notes); files are 034.
- **Consensus hides multi-district markets (431)** — verdict: low; evidence: sampled conflicts are district renames; rule matches plan ("data-backed values only"); accepted, noted in Implementation Notes.
- **Untrimmed district stored despite `btrim` filter** — verdict: low. Route: patch (`btrim()` on selected/grouped district in both sources); re-dry-run confirmed 6,618/0.
- **Fallback matches `geo_entity.market_name` vs 024's `market_alias.raw_name`** — verdict: low/false; normalization identical, fallback engaged 0 rows live.
- **Down resets all `district_name` to NULL** — verified exact pre-034 state (all 6,618 NULL) and rolled-back down restores it. Verdict: false (safe).
- **REQ-12 evidence missing from Verification** — re-checked live 2026-12-16: `commodity_entity` 368 rows, 0 missing group/storability/max_horizon_days; added to Results. Route: patch docs.
- **Alias duplicate join / padded names** — checked: 7,887 alias pairs all distinct, 0 padded district names. Verdict: false.
