# Phase G — Completeness per day

**STATUS:** PROPOSED
**LAST UPDATED:** 2026-12-13
**STATUS EVIDENCE:** 2026-12-13 — read-only `psql` against `127.0.0.1:5433/market_intel` plus
1-request-per-second walks of the data.gov.in history resource (`/tmp` probe scripts, results in
`/tmp/g1.jsonl`, `/tmp/g2.jsonl`, `/tmp/g3.jsonl`); `pytest -q` 219 passed / 4 failed (all four are
pre-existing data-state assertions, see §G7); no database writes except two rolled-back transactions.

Scope: why a stored day holds less than upstream, how much is missing, whether a re-load can
duplicate rows, and how to run the backfill on the VM safely.

## G1 — Why stored rows are 6–32% of upstream

Five causes, in order of size. Ratios below are `canonical rows / upstream rows` for the same
`arrival_date`, measured with a full page walk (1 req/s) and a `SELECT count(*)` on the laptop DB.

| date | upstream rows | upstream keys | landing | canonical | ratio |
|---|---|---|---|---|---|
| 2026-11-25 | 23,068 | 20,205 | 90 | 15,221 | 0.66 |
| 2026-12-05 | 19,934 | 16,773 | 8,731 | 8,731 | 0.44 |
| 2026-12-10 | 22,352 | 17,939 | 17,332 | 12,730 | 0.57 |
| 2026-12-12 | 13,818 | 12,508 | 12,665 | 12,665 | 0.92 |
| 2026-12-13 | 4 | 4 | 6,021 | 6,021 | n/a (today not yet published) |

By-state split, upstream rows vs canonical rows (feed spelling on the left):

| state | 2026-11-25 | 2026-12-05 | 2026-12-10 | 2026-12-12 |
|---|---|---|---|---|
| Tamil Nadu | 7,138 / 7,038 | 6,918 / 6,517 | 7,121 / 6,749 | 6,588 / 6,896 |
| Madhya Pradesh | 2,554 / 1,151 | 2,030 / 109 | 2,348 / 742 | 703 / 657 |
| Uttar Pradesh | 2,013 / 308 | 1,813 / 246 | 1,902 / 285 | 1,432 / 216 |
| Keralam → Kerala | 1,788 / 927 | 1,327 / 337 | 1,651 / 585 | — |
| Maharashtra | 1,594 / 764 | 1,276 / 118 | 1,517 / 537 | 989 / 962 |

1. **Partial snapshot — the dominant cause.** The daily resource holds only the current day and is
   rewritten each morning, so a run captures the mandis that had reported by that moment. Tamil Nadu's
   Uzhavar Sandhai markets report early (95–100% captured); Uttar Pradesh and Madhya Pradesh report
   through the day (8–45% captured). `daily_import_log` shows the 2026-11-25 run at 16:14–16:18 IST,
   not 22:00.
2. **Source coverage in the parquet era (2025-11-07 … 2026-04-21).** Those days have 26–27 states but
   only 1,171–1,561 markets and 186–195 commodities (2025-12-10: 5,776 rows) against 2,230 markets /
   259 commodities on a complete day (2026-07-15: 21,595 rows). The archive itself was thin: all states,
   fewer mandis. Median ratio for the era is 0.314, which is the 6–32% figure.
3. **State filter.** `deploy/nirvana/docker-compose.prod.yml:25` sets
   `INGEST_STATES: ${INGEST_STATES:-Karnataka}` — on the VM the nightly ingest keeps one state unless
   the variable is overridden. The laptop's `.env` has `INGEST_STATES=ALL`, which is why local days are
   not filtered this way.
4. **Dedupe.** Small: 321 of 21,929 upstream rows (1.5%) on 2026-07-15 repeat a business key already in
   the same snapshot.
5. **`source_file` / landing is not a mirror.** `public.mandi_prices` covers 1,186 of 2,534 days in
   range; the daily path promotes straight into `market_intel`, so a day can have 15,221 canonical rows
   and 90 landing rows (2026-11-25). A small landing number is not evidence of missing data by itself.

## G2 — Ten random days per year, 2020–2026

`<G2 TABLE>`

## G3 — Every date since 2025-11-07 below 0.98

- Range 2025-11-07 … 2026-12-13: **402 days** — **257 with zero rows**, 145 with rows.
- Of the 145 days with rows, **140 are below 0.98** (only five clear it: the four backfilled days
  2026-04-14/15/16 and 2026-07-15, plus today). **397 days in total are below 0.98.**
- Distribution of the partial days: 2025-11: 2, 2025-12: 31, 2026-01: 31, 2026-02: 28, 2026-03: 26,
  2026-04: 18, 2026-11: 1, 2026-12: 3. Median ratio 0.314.
- Runtime, measured not estimated: one `total`-only probe per day (limit=1000, offset=0) took
  **276.5 s for 145 days ≈ 1.9 s/day**; a full 402-day sweep at that rate is ≈ 13 min. A distinct-key
  walk (10 pages for a 10k-row day, 22 for a 22k-row day, 1 req/s) takes 12–70 s per day, so
  distinct-key coverage for all 397 days is ≈ 4–5 h.

## G4 — The 332-row shortfall on 2026-07-15

| stage | rows | delta | cause |
|---|---|---|---|
| upstream API `total` | 21,929 | — | |
| distinct 6-column business keys | 21,608 | −321 | rows repeating `State,District,Market,Commodity,Variety,Grade` inside the same day's snapshot |
| `public.mandi_prices` (landing) | 21,597 | −11 | the landing unique key is 5 columns (`commodity, mandi, arrival_date, variety, grade`): same mandi name, commodity, variety and grade in two districts collapse into one row |
| `market_intel.mandi_prices` (canonical, descended from this load) | 21,595 | −2 | remaining key collision at promotion |

321 + 11 = 332. The landing table holds 21,597 rows and 21,597 distinct 5-column keys, so nothing was
lost in the write itself.

## G5 — Duplicate risk: two different business keys

Laptop (`market_intel.mandi_prices`):

```sql
CREATE UNIQUE INDEX uq_mandi_price_record ON market_intel.mandi_prices
  USING btree (state_name, district_name, market_name, commodity_name,
               variety, grade, arrival_date, source_file);
```

VM (`deploy/nirvana/restore-fpi.sh`):

```sql
CREATE UNIQUE INDEX ux_mandi_prices_business_key ON market_intel.mandi_prices
  USING btree (state_name, district_name, market_name, arrival_date,
               commodity_name, variety, grade) NULLS NOT DISTINCT;
```

Three rolled-back tests on the laptop (nothing committed):

1. **Laptop index, same day under a new `source_file`** — inserting one existing 2026-07-15 row with
   `source_file='probe:same-day-other-source'` succeeded: 21,595 → 21,596 rows. The `source_file`
   column is part of the key, so the index does not stop it.
2. **VM index shape** — the same insert into a temp table with
   `(…7 columns…) NULLS NOT DISTINCT` raised `duplicate key value violates unique constraint`
   (SQLSTATE 23505). The VM key does stop an exact-repeat re-load.
3. **The real promotion, replayed** — running the production `CanonicalUpsert` for 2026-07-15 with
   `source_file='data.gov.in:history:2026-07-15'` inserted **7,765 rows** into a day that already had
   21,595 (rolled back). The anti-join matches on raw strings, and the same mandi is spelled
   `Tamarainagar (Uzhavar Sandhai )` before 2026-04-14 and `Tamarainagar(Uzhavar Sandhai )` after, so
   36% of the day looks new. Matching with whitespace removed reconciles **21,207 of 21,595 rows**.

So: an exact re-load under a different `source_file` cannot duplicate *on the VM*, but a re-load after
the feed changes its spelling duplicates on **both** machines, and the laptop can duplicate on an
identical re-load as well. Duplicates already exist locally: the suite's
`test_no_duplicate_business_keys` counts **6,637 duplicate 7-column groups** (2026-04-14..16 alone has
6,628).

Proposed migration (not written, waiting for approval):

```sql
-- 1. de-duplicate existing rows, keeping the earliest id per group
-- 2. replace the key with a whitespace-normalised expression index
CREATE UNIQUE INDEX ux_mandi_prices_business_key_norm ON market_intel.mandi_prices
  USING btree (state_name, district_name,
               regexp_replace(upper(btrim(market_name)), '\s+', '', 'g'),
               arrival_date, commodity_name, variety, grade) NULLS NOT DISTINCT;
-- 3. make CanonicalUpsert's NOT EXISTS use the same expression
```

## G6 — `lab/backfill_history.py` hardening

Changed behaviour (all covered by `tests/test_backfill_history.py`, 16 tests, mocked HTTP, no DB):

- **Dry run is the default**; `--apply` is required to write. `--dry-run` still parses.
- **Resumable**: a day whose best logged ratio is ≥ `--threshold` (0.98) is skipped; `--force` re-fetches.
- **One JSON line per day** on `--log` (default `logs/backfill_history.jsonl`), including dry runs and
  errors; apply records carry `landing_before` so a rollback can scope itself.
- **Three consecutive errors abort** with exit code 3 instead of walking the rest of the range.
- **429 is honoured** through `Retry-After` (capped at 120 s); transport and truncated-JSON failures
  retry with exponential backoff.
- **The API key is redacted** from every message the tool emits, and the `httpx` logger is silenced
  because it logs full request URLs.
- **Promotion stays once per day.** Measured on 2026-07-15 (rolled-back transaction): fetch **41.3 s**,
  mapping 0.2 s, landing `executemany` **2.8 s**, promotion **3.7 s**, count 0.0 s → 48 s total, 86%
  network. Promoting per page would add ~0.17 s per page for no benefit.

Real dry run: `--from 2026-07-16 --to 2026-07-16` walked 20,777 upstream rows in 20 pages, reported
`upstream=20777 fetched=20777 landing=0 promoted=0 dry_run=True`, and wrote one JSONL line.

## G7 — A portable subset under 280 s

`services/forecast/pytest.ini` registers the `live` marker ("needs the real dev Postgres behind
DATABASE_URL"). Thirteen DB-wired modules and the four DB-wired classes in `test_phase_b.py` carry it.

| run | before | after |
|---|---|---|
| `pytest -q` (everything) | 207 tests, 535 s, 4 failed / 203 passed | 223 tests, 529 s, 4 failed / 219 passed |
| `pytest -q -m "live"` | — | 124 collected |
| `pytest -q -m "not live"` | — | **99 passed in 3.2 s** |

No test was skipped, deleted or weakened: the default run still collects all 223. The four failures are
data-state assertions that were failing before this phase — `test_no_duplicate_business_keys`
(6,637 groups), `test_no_unmigrated_valid_public_rows` (310,753 landing rows not promoted),
`test_every_commodity_spelling_is_aliased` (4 spellings), `test_quality_mart_covers_every_series`
(120,908 != 128,137). Their counts grew because earlier backfill runs added rows; the assertions
themselves are unchanged.

## G8 — Running the backfill on the VM

The API image does **not** contain `lab/` (the Dockerfile copies `app/` and `scripts/`), so copy the
module into the running container first. `sudo podman cp` as root writes a root-owned file, so create
the directory and hand it to the API uid:

```bash
# on 170.23.67.23, /opt/cropfresh
sudo podman exec fpi-api mkdir -p /srv/lab
sudo podman cp services/forecast/lab/backfill_history.py fpi-api:/srv/lab/backfill_history.py
sudo podman exec -u root fpi-api chown -R 10001:10001 /srv/lab

# 1. dry run first: no writes, one JSON line per day
sudo podman exec -e PYTHONPATH=/srv -e INGEST_STATES=ALL fpi-api \
  python -m lab.backfill_history --from 2026-05-01 --to 2026-05-02 \
  --log /srv/logs/backfill_history.jsonl

# 2. apply the range once the dry run looks right
sudo podman exec -e PYTHONPATH=/srv -e INGEST_STATES=ALL fpi-api \
  python -m lab.backfill_history --from 2026-05-01 --to 2026-12-12 --apply \
  --log /srv/logs/backfill_history.jsonl
```

The copy is lost when the container is recreated; re-copy after a deploy, or add `lab/` to the
Dockerfile. Re-running is safe: the JSONL log skips days already at ≥ 0.98.

Verify afterwards:

```sql
-- rows and days per month, only what the backfill wrote
SELECT date_trunc('month', arrival_date)::date AS m,
       count(DISTINCT arrival_date) AS days, count(*) AS rows,
       count(DISTINCT commodity_name) AS commodities,
       count(DISTINCT market_name) AS markets
FROM market_intel.mandi_prices
WHERE source_file LIKE 'data.gov.in:history:%'
  AND arrival_date BETWEEN DATE '2026-05-01' AND DATE '2026-12-12'
GROUP BY 1 ORDER BY 1;

-- duplicates by the 7-column business key (must be 0 extra rows per group)
SELECT count(*) AS dup_groups, coalesce(sum(n) - count(*), 0) AS extra_rows
FROM (
  SELECT state_name, district_name, market_name, arrival_date,
         commodity_name, variety, grade, count(*) n
  FROM market_intel.mandi_prices
  WHERE arrival_date BETWEEN DATE '2026-05-01' AND DATE '2026-12-12'
  GROUP BY 1,2,3,4,5,6,7 HAVING count(*) > 1
) d;
```

Rollback — only the rows the backfill inserted. Canonical rows are labelled by `source_file`, so the
delete is exact:

```sql
BEGIN;
SELECT arrival_date, count(*) FROM market_intel.mandi_prices
 WHERE source_file LIKE 'data.gov.in:history:%'
   AND arrival_date BETWEEN DATE '2026-05-01' AND DATE '2026-12-12'
 GROUP BY 1 ORDER BY 1;          -- read it before deleting
DELETE FROM market_intel.mandi_prices
 WHERE source_file LIKE 'data.gov.in:history:%'
   AND arrival_date BETWEEN DATE '2026-05-01' AND DATE '2026-12-12';
COMMIT;
```

Landing rows carry no provenance (`source` is `data.gov.in` for every writer), so only clear landing
for days that had none before the run — the JSONL record's `landing_before`:

```bash
jq -r 'select(.landing_before == 0) | .date' logs/backfill_history.jsonl   # on the VM: /srv/logs/...
```

```sql
DELETE FROM public.mandi_prices
 WHERE arrival_date = ANY (ARRAY['2026-05-01','2026-05-02']::date[]);  -- paste the jq list
```
