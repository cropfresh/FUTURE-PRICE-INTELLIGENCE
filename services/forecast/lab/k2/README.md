# K2 — market/commodity identity migrations (019–022)

Four migrations make `market_intel.mandi_prices` identity-stable. They are
written and dry-run verified; **they are not applied** — K3 applies them.

| file | what it does |
|---|---|
| `019_mandi_prices_dedupe` | one row per 7-column business key; extras archived with a reason; `ux_mandi_prices_business_key`; `v_dupe_review` |
| `020_market_identity` | `market_master` / `market_alias` / `market_merge_evidence`, R3's merge rules, `v_market_merge_review`, `v_place_rename_candidates` |
| `021_commodity_identity` | three missing master commodities, four alias rows, `commodity_category` from `db/migrations/021_commodity_category.csv` |
| `022_price_identity_view` | `grade_group_map`, the identity view `v_mandi_prices_clean`, `v_mandi_prices_price_clean`, `v_price_identity_quarantine` |

Every file has its own `BEGIN;`/`COMMIT;` and its `.down.sql` inverse.

## Dry run (safe: ends in ROLLBACK)

```bash
services/forecast/lab/k2/run_k2.sh            # 019..022, twice, with assertions
services/forecast/lab/k2/run_k2.sh 019 020    # a prefix, no assertions
services/forecast/lab/k2/roundtrip.sh         # up 019..022 then down 022..019
```

`roundtrip.sh` is the only thing that exercises the `.down.sql` scripts: it
applies all four, then undoes them 022 → 019, and checks the counts return to
where they started (28,338,459 rows, the 14-column view, no K2 objects left).
It ends in `ROLLBACK` too.

It applies the migrations inside one transaction, prints the R1–R8 assertions,
applies them a second time, prints them again, compares a content snapshot
(`snapshot.sql` / `compare.sql`) and rolls everything back. Exit status is
psql's; a failed assertion raises and fails the run.

Expect ~15 minutes on the dev laptop: 019 is a 28 M-row aggregate plus a unique
index build, 020's merge evidence is three passes over 28 M rows, and all of it
runs twice.

## Apply (K3 — needs sign-off)

Run from the repository root — 021 loads its CSV by relative path.

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/019_mandi_prices_dedupe.up.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/020_market_identity.up.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/021_commodity_identity.up.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/migrations/022_price_identity_view.up.sql
```

Then:

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f services/forecast/lab/k2/assertions.sql
cd services/forecast && .venv/bin/python -m pytest tests/test_phase_k2_identity.py -q
```

The tests skip while the objects are absent, so they start enforcing the
contract the moment 022 has run.

## Undo

Down scripts in reverse order (022 first): each restores what its up script
changed. 019's down script puts every archived row back and drops the unique
index, so it must run while `v_dupe_review`/the archive still exist.

## Decisions baked in

- Rows whose duplicate prices *differ* (4 keys, 8 rows) are archived with
  `dedupe_reason = 'price_differs'` rather than left in place, because a literal
  in-place keep makes `ux_mandi_prices_business_key` impossible. Nothing is
  lost: `v_dupe_review` shows them beside their surviving row and 019's down
  script restores them.
- Only R3's full rule set merges spellings; a pair that fails the price or the
  90-day-gap test is queued in `v_market_merge_review`. Approving one later is
  an `INSERT` into `market_alias` with `match_rule = 'manual'`, which 020 never
  overwrites.
- `market_id` stability comes from `market_alias`: a name already mapped keeps
  its id on every re-run, even if the evidence changes.
- `v_mandi_prices_clean` no longer filters bad prices (it has `is_price_clean`);
  `v_mandi_prices_price_clean` is the old row set for callers that relied on it.
