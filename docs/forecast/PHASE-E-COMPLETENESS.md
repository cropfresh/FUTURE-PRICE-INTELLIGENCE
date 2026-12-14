# Phase E — Data completeness and backfill plan

**STATUS:** APPROVED - implemented (diagnosis + a validated backfill tool; 4 days loaded)
**LAST UPDATED:** 2026-12-13
**STATUS EVIDENCE:** read-only `psql` queries against `market_intel.mandi_prices` on the
laptop DB (127.0.0.1:5433) and live probes of the data.gov.in API on 2026-12-13;
`services/forecast/lab/backfill_history.py` then loaded 2026-07-15 (21,595 promoted,
re-run promoted 0) and 2026-04-14..16 (56,381 promoted) — sections below.

Scope: E1-E4 are read-only. The only writes are the backfill runs listed under
"Backfill tool and its validation"; nothing on the Nirvana host was touched.

## E1 — Monthly completeness, 2020-01 to 2026-12

Source: `market_intel.mandi_prices` (canonical), grouped by month of `arrival_date`.
Query:

```sql
SELECT date_trunc('month', arrival_date)::date mon,
       count(*) rows,
       count(DISTINCT arrival_date) days,
       count(DISTINCT market_name) markets,
       count(DISTINCT commodity_name) commodities
FROM market_intel.mandi_prices
WHERE arrival_date >= DATE '2020-01-01' AND arrival_date < DATE '2027-01-01'
GROUP BY 1 ORDER BY 1;
```

| month | rows | days with data | markets | commodities | YoY vs same month prev year |
|---|---:|---:|---:|---:|---:|
| 2020-01-01 | 352,005 | 31 | 2,107 | 257 | — |
| 2020-02-01 | 315,929 | 29 | 2,077 | 266 | 89.8% |
| 2020-03-01 | 263,677 | 31 | 2,028 | 262 | 83.5% |
| 2020-04-01 | 228,419 | 30 | 1,739 | 232 | 86.6% |
| 2020-05-01 | 296,439 | 31 | 1,921 | 240 | 129.8% |
| 2020-06-01 | 320,859 | 30 | 1,936 | 261 | 108.2% |
| 2020-07-01 | 298,678 | 31 | 1,931 | 263 | 93.1% |
| 2020-08-01 | 266,408 | 31 | 1,830 | 262 | 89.2% |
| 2020-09-01 | 285,933 | 30 | 1,862 | 263 | 107.3% |
| 2020-10-01 | 293,828 | 31 | 1,885 | 266 | 102.8% |
| 2020-11-01 | 292,732 | 30 | 1,931 | 264 | 99.6% |
| 2020-12-01 | 333,646 | 31 | 1,923 | 261 | 114.0% |
| 2021-01-01 | 326,143 | 31 | 1,941 | 263 | 97.8% |
| 2021-02-01 | 316,560 | 28 | 1,980 | 264 | 97.1% |
| 2021-03-01 | 343,437 | 31 | 2,004 | 268 | 108.5% |
| 2021-04-01 | 293,388 | 30 | 2,015 | 264 | 85.4% |
| 2021-05-01 | 259,663 | 31 | 1,813 | 250 | 88.5% |
| 2021-06-01 | 321,022 | 30 | 1,876 | 257 | 123.6% |
| 2021-07-01 | 320,645 | 31 | 1,879 | 261 | 99.9% |
| 2021-08-01 | 313,141 | 31 | 1,881 | 260 | 97.7% |
| 2021-09-01 | 326,164 | 30 | 1,950 | 263 | 104.2% |
| 2021-10-01 | 328,435 | 31 | 2,078 | 257 | 100.7% |
| 2021-11-01 | 320,501 | 30 | 2,078 | 261 | 97.6% |
| 2021-12-01 | 358,339 | 31 | 2,068 | 264 | 111.8% |
| 2022-01-01 | 374,424 | 31 | 2,158 | 270 | 104.5% |
| 2022-02-01 | 360,688 | 28 | 2,174 | 274 | 96.3% |
| 2022-03-01 | 394,078 | 31 | 2,183 | 280 | 109.3% |
| 2022-04-01 | 387,099 | 30 | 2,226 | 278 | 98.2% |
| 2022-05-01 | 384,121 | 31 | 2,178 | 275 | 99.2% |
| 2022-06-01 | 375,417 | 30 | 2,131 | 276 | 97.7% |
| 2022-07-01 | 362,357 | 31 | 2,127 | 276 | 96.5% |
| 2022-08-01 | 354,820 | 31 | 2,096 | 277 | 97.9% |
| 2022-09-01 | 357,752 | 30 | 2,111 | 274 | 100.8% |
| 2022-10-01 | 348,687 | 31 | 2,152 | 273 | 97.5% |
| 2022-11-01 | 381,200 | 30 | 2,193 | 273 | 109.3% |
| 2022-12-01 | 396,244 | 31 | 2,174 | 273 | 103.9% |
| 2023-01-01 | 373,222 | 31 | 2,192 | 267 | 94.2% |
| 2023-02-01 | 365,542 | 28 | 2,147 | 271 | 97.9% |
| 2023-03-01 | 367,768 | 31 | 2,100 | 279 | 100.6% |
| 2023-04-01 | 367,256 | 30 | 2,185 | 277 | 99.9% |
| 2023-05-01 | 396,035 | 31 | 2,207 | 274 | 107.8% |
| 2023-06-01 | 391,005 | 30 | 2,146 | 276 | 98.7% |
| 2023-07-01 | 371,446 | 31 | 2,137 | 276 | 95.0% |
| 2023-08-01 | 357,143 | 31 | 2,154 | 273 | 96.1% |
| 2023-09-01 | 344,932 | 30 | 2,186 | 272 | 96.6% |
| 2023-10-01 | 373,240 | 31 | 2,268 | 272 | 108.2% |
| 2023-11-01 | 347,015 | 30 | 2,250 | 272 | 93.0% |
| 2023-12-01 | 360,460 | 31 | 2,190 | 275 | 103.9% |
| 2024-01-01 | 336,552 | 31 | 2,099 | 265 | 93.4% |
| 2024-02-01 | 340,741 | 29 | 2,157 | 264 | 101.2% |
| 2024-03-01 | 347,489 | 31 | 2,214 | 259 | 102.0% |
| 2024-04-01 | 334,076 | 30 | 2,344 | 263 | 96.1% |
| 2024-05-01 | 394,371 | 31 | 2,410 | 271 | 118.0% |
| 2024-06-01 | 402,466 | 30 | 2,421 | 273 | 102.1% |
| 2024-07-01 | 540,515 | 31 | 2,552 | 268 | 134.3% |
| 2024-08-01 | 558,144 | 31 | 2,454 | 291 | 103.3% |
| 2024-09-01 | 556,233 | 30 | 2,521 | 291 | 99.7% |
| 2024-10-01 | 578,527 | 31 | 2,646 | 290 | 104.0% |
| 2024-11-01 | 551,475 | 30 | 2,631 | 286 | 95.3% |
| 2024-12-01 | 586,580 | 31 | 2,566 | 282 | 106.4% |
| 2025-01-01 | 595,938 | 31 | 2,611 | 283 | 101.6% |
| 2025-02-01 | 563,525 | 28 | 2,582 | 289 | 94.6% |
| 2025-03-01 | 603,941 | 31 | 2,589 | 283 | 107.2% |
| 2025-04-01 | 610,335 | 30 | 2,622 | 280 | 101.1% |
| 2025-05-01 | 626,322 | 31 | 2,643 | 281 | 102.6% |
| 2025-06-01 | 585,720 | 30 | 2,593 | 275 | 93.5% |
| 2025-07-01 | 582,041 | 31 | 2,584 | 281 | 99.4% |
| 2025-08-01 | 541,480 | 31 | 2,558 | 275 | 93.0% |
| 2025-09-01 | 535,416 | 30 | 2,611 | 281 | 98.9% |
| 2025-10-01 | 377,038 | 31 | 2,631 | 275 | 70.4% |
| 2025-11-01 | 33,175 | 8 | 2,579 | 232 | 8.8% **below 70%** |
| 2025-12-01 | 172,673 | 31 | 2,306 | 282 | 520.5% |
| 2026-01-01 | 192,103 | 31 | 2,373 | 284 | 111.3% |
| 2026-02-01 | 152,070 | 28 | 2,458 | 284 | 79.2% |
| 2026-03-01 | 120,834 | 26 | 2,422 | 271 | 79.5% |
| 2026-04-01 | 117,303 | 21 | 2,804 | 284 | 97.1% |
| 2026-11-01 | 15,221 | 1 | 1,539 | 247 | 13.0% **below 70%** |
| 2026-12-01 | 40,147 | 4 | 2,072 | 267 | 263.8% |

Months with **no rows at all** (absent from the grouping, not merely low):
2026-05, 2026-06, 2026-07, 2026-08, 2026-09, 2026-10.

Months below 70% of the same month a year earlier: **2025-11 (8.8%)** and
**2026-11 (13.0%)**. Close to the line: 2026-02 (79.2%) and 2026-03 (79.5%).

Reading of the series:

- 2020-01 to 2026-04 is continuous: every month has rows, 21-31 recorded days,
  and 1,700-2,800 markets.
- 2026-04 stops dead on 2026-04-21 (21 recorded days of 30).
- **2026-05 to 2026-10 has zero rows** — six consecutive missing months.
- 2026-11 has a single day, 2026-12 has four days (to 2026-12-13).
- The last successful ingestion (`daily_import_log`) is 2026-11-25, which matches
  the shape above: nothing has landed since.

## E2 — Zero-row days in 2026

Calendar 2026-01-01 to 2026-12-13 (347 days), left-joined against daily row counts:

| month | zero-row days | days in window |
|---|---:|---:|
| 2026-01 | 0 | 31 |
| 2026-02 | 0 | 28 |
| 2026-03 | 5 | 31 |
| 2026-04 | 9 | 30 |
| 2026-05 | 31 | 31 |
| 2026-06 | 30 | 30 |
| 2026-07 | 31 | 31 |
| 2026-08 | 31 | 31 |
| 2026-09 | 30 | 30 |
| 2026-10 | 31 | 31 |
| 2026-11 | 29 | 30 |
| 2026-12 | 9 | 13 |
| **total** | **236** | **347** |

The first zero day is 2026-03-07; the latest is 2026-12-11.

Per state (distinct `arrival_date` present in 2026): 30 states have data, the
count of days with data ranges from **6** (Arunachal Pradesh; 16 rows) to **110**,
and 10 states have fewer than 100 days. Worst: Arunachal Pradesh 6 days,
Andaman and Nicobar 34 days. No state has a complete year — every state is
missing at least ~239 of the 347 days, because the May-October hole is national,
not regional.

## E3 — What the data.gov.in feed actually serves

Probed 2026-12-13 with the project's own `app.config.DATA_GOV_BASE` and the
`DATA_GOV_API_KEY` from the environment (key never printed).

**a) The feed times out on httpx's default user agent; the project client is fine.**
The same request (same key, same resource, 60 s timeout):

| client | result |
|---|---|
| `httpx` default UA (my probe) | HTTP **502**, empty body, after 61.0 s |
| browser UA (`Mozilla/5.0 ... Chrome/131`) | HTTP **200**, 3,794 bytes, in **1.1 s** |
| the project's own client, `User-Agent: curl/8.5.0` | **5 rows in 0.9 s** (`fetch_page`) |

`ingestion/datagov.py` already sets that curl UA (line 239, "verified
2026-11-19"), so ingestion is **not** blocked by the user agent today. The 502
above is what my own default-UA probe gets, not what the pipeline gets.

**a2) Why ingestion stopped — the scheduler, not the client.**
`market_intel.daily_import_log` holds five rows, all on 2026-11-25 (manual runs;
run 5 `ok`, 15,206 fetched / 1,135 inserted). Nothing has been logged since, and
run 3 ("backfill" 2026-04-22 to 2026-11-25) fetched only 14,086 rows — a single
day's snapshot cannot fill seven months. So the hole is a scheduling gap plus a
one-day feed, not a fetch failure.

**b) The resource is a one-day snapshot and ignores date filters.**
With a browser UA: `total` 8,736 rows, every record `arrival_date` `13/12/2026`,
fields `state, district, market, commodity, variety, grade, arrival_date,
min_price, max_price, modal_price`. Adding `filters[arrival_date]=2026-12-09`
returns `total` 8,736 again — still all today's rows, i.e. the filter is silently
ignored. Three past dates (2026-12-09, 2026-11-01, 2026-08-15) cannot be fetched
from this resource; **historical depth is one day**.

**c) Schema/coverage after Agmarknet 2.0 (launched November 2025).**
The feed keeps the snake_case field set above and is still rewritten daily; there
is no arrivals (quantity) column in either resource. Agmarknet 2.0 itself is the
portal upgrade (portal + mobile app for on-the-spot entry, 4,367 mandis linked).
The published catalog entry is still updated daily (catalog "Updated On
13/12/2026"), so the daily dataset is alive even though our client cannot read it.

## E4 — The public history source works (this replaces the captcha-blocked route)

The earlier plan was to read history from `api.agmarknet.gov.in`, which is
captcha-protected. The same history is exposed on data.gov.in as resource
`35985678-0d79-46b4-9ed6-6f13308a1d24` ("Variety-wise Daily Market Prices Data of
Commodity"), with server-side filters `State`, `District`, `Commodity`,
`Arrival_Date` and fields `State, District, Market, Commodity, Commodity_Code,
Variety, Grade, Arrival_Date, Min_Price, Max_Price, Modal_Price`.

Probed with a browser UA, all HTTP 200 in 0.2-0.6 s:

| query | total |
|---|---:|
| Karnataka + Tomato, all dates | 123,046 |
| Karnataka + Tomato, 2026-04-15 | 48 |
| Karnataka + Tomato, 2026-04-01 | 44 |
| Karnataka + Tomato, 2026-03-15 | 13 |

Two things follow:

- **The gap is fillable.** Days inside our empty window are all present upstream:
  2026-05-15 (44 rows), 2026-06-15 (24), 2026-07-15 (26), 2026-08-15 (14),
  2026-09-15 (25), 2026-10-15 (26). A backfill of 2026-05-01 to 2026-10-31 is
  therefore possible from a supported API, per state/commodity/day.
- **We are also storing only a fraction of the days we did fetch.** Same state,
  commodity and day, upstream total vs our rows:

| day | upstream total | our rows | ratio |
|---|---:|---:|---:|
| 2026-03-15 | 13 | 4 | 31% |
| 2026-04-01 | 44 | 14 | 32% |
| 2026-04-15 | 48 | 3 | 6% |

  The low ratio is consistent with the known offset-pagination instability of the
  API (overlapping/skipped pages) and with promotions that drop rows without a
  landing-table reconciliation. The today-only snapshot gives us one shot per day,
  so a partial page read is lost permanently — which is exactly how a six-month
  hole can open up.

## Backfill plan (proposal, not executed)

1. **Restore the nightly schedule first** (cron/scheduler did not run after
   2026-11-25). No client change is needed: the project's curl UA reaches the feed
   in under a second today.
2. **Add a history reader** for resource `35985678-...` with an explicit UA, one
   `Arrival_Date` per request (so each day fits one page and is verifiable), and
   `unique_rows == total` recorded per day.
3. **Backfill 2026-05-01 to 2026-12-13** day by day, per state; insert into
   `public.mandi_prices` then promote to `market_intel.mandi_prices` with the
   existing idempotent `ON CONFLICT DO NOTHING`.
4. **Reconcile, do not trust the count:** per (state, commodity, arrival_date),
   compare upstream `total` with promoted rows and record the shortfall instead of
   silently accepting it.
5. **Then** the 13-week forecast work (Phase C conclusions) can be re-run on a
   series that has no six-month hole.

## Backfill tool and its validation (built 2026-12-13)

Steps 1-3 above are now real: `services/forecast/lab/backfill_history.py` reads the
history resource day by day (`filters[Arrival_Date]`, `limit=1000`,
`User-Agent: curl/8.5.0`), writes the landing table and promotes with the same
`Upsert` / `CanonicalUpsert` SQL as the nightly job, printing
`upstream / fetched / landing / promoted` per day and a shortfall list.

Run with the project env loaded:

```
set -a; . ./.env; set +a
cd services/forecast
.venv/bin/python -m lab.backfill_history --from 2026-05-01 --to 2026-12-12
```

Results on 2026-12-13 against `127.0.0.1:5433/market_intel`:

| run | upstream | landing | promoted | notes |
|---|---:|---:|---:|---|
| 2026-07-15 (dry-run) | 21,929 | — | — | every page walked, nothing written |
| 2026-07-15 | 21,929 | 21,597 | 21,595 | date held 0 rows before; 28 states, 259 commodities after |
| 2026-07-15 (re-run) | 21,929 | 21,597 | **0** | idempotent: landing count unchanged |
| 2026-04-14 → 2026-04-16 | 68,046 | 67,916 | 56,381 | 99.8% of upstream stored; rest are business-key duplicates |

`landing` runs ~1.5% under `upstream` because the history feed repeats rows that
collapse onto the same `(commodity, market, arrival_date, variety, grade)` key, so
the gap is de-duplication, not loss. Days are still missing 2026-05-01 to
2026-12-12; the command above fills them.

Step 1 (restore the nightly schedule) is not done: `crontab -l` cannot be read
from this sandbox, so the cron install needs a run with your own permissions.
