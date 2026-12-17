# Deferred work — epic-data-truth code review round, 2026-12-15

Review of the four built stories (1.1–1.4) before acceptance; findings F1–F5, 11 rejected.
F1–F3 were patched in the same round (migration 033, `ok` flags, test pins — see PLAN.md,
story 1.4 notes). Two findings were real but not patchable without a decision or a
ticket-file edit; they are recorded here.

## D1 — `unclassed_gap_days` reads 0 until the gated ledger rebuild (was F4, medium)

- **Where:** `services/forecast/app/health.py` `continuity_indicator` (the
  `unclassed_gap_days` field of the `/admin/health` `continuity` payload).
- **Finding:** `calendar_gaps` holds 0 rows (the live rebuild is one of the three
  writes gated on written user approval), so the indicator currently computes its
  gap total over an empty ledger: `unclassed_gap_days` reads 0 not because every
  day is classed but because nothing is stored yet. Documented in the story-1.3
  plan as gated; reported here so it is not mistaken for a healthy zero.
- **Disproves nothing / not a code bug.** The dry run re-proved the rebuild scope
  (8,399,520 records / 57,720,832 gap-days) and rolled back.
- **Unblocks when:** the user approves the 1.3 ledger rebuild (`--apply`); the
  field then reports the real count.
- **Source lens:** edge-case-hunter.

## D2 — migration 030 has no covering ticket (was F5, low)

- **Where:** `db/migrations/030_grade_group_td2_faq.up.sql`.
- **Finding:** no story or epic file in the ticket tree references 030, so the
  applied change is not traceable to an approved ticket (traceability gap, not a
  code defect — the migration itself matches its name and has a working `.down`).
- **Unblocks when:** a ticket-file entry (epic-data-truth or the owning epic)
  names 030 with its rationale, or the migration is re-homed under an existing
  story's file list. Fix edits ticket files only.
- **Resolved 2026-12-16:** migration 030 is now named in the story 1.2 ticket
  file — `story-one-row-per-mandi-day.md` `context` + `References` (grade-group
  row `td 2(faq)` → `faq_local` for the one 2026-09-17 "TD 2 (FAQ)" row;
  applied 2026-12-14, idempotent). Ticket-file edits only; no code change.
- **Source lens:** blind-hunter.

## Deferred from: code review of story-horizon-cap-crop-ceilings-plan (2026-12-17)

- `classify()` assumes `commodity_name` is unique in `market_intel.commodity_entity` — `services/forecast/app/horizon_policy.py:60-72` (edge-case-hunter; maybe-false, medium if true). The table has no unique constraint on `commodity_name`; checked 2026-12-17: 0 duplicates in 368 rows. If two entities ever share a name, the policy picks an arbitrary row and ceiling. Unblocks/settles when: re-run `select commodity_name, count(*) from market_intel.commodity_entity group by 1 having count(*) > 1` after any seed or migration change; add a unique index or a deterministic pick if one appears.
