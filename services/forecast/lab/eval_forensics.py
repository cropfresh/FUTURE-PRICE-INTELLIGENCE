#!/usr/bin/env python3
"""Live evaluation forensics and repair (Phase A, P0; story 1.1).

Answers one question with numbers: why does the live accuracy the API publishes
diverge from the backtest buckets, and which part of that divergence is a bug?

    python lab/eval_forensics.py              # audit only, no writes
    python lab/eval_forensics.py --repair     # DRY RUN: report what would change
    python lab/eval_forensics.py --repair --apply   # write (needs written approval)
    python lab/eval_forensics.py --verify     # assertions; exit 1 on failure
    python lab/eval_forensics.py --show-sql   # print every audit query
    python lab/eval_forensics.py --json out.json

What it checks, in order, because each one changes the others:

1. Statistic. The API published a live *mean* beside a backtest *median*.
2. Benchmark. horizon_selection.mape is a min over four models measured on the
   folds that selected the winner; model_selection.holdout_mape is the honest
   number for the same pairs.
3. Scoring population. Rows whose generated_at is after their forecast date are
   look-ahead; rows with lead 0 are nowcasts. Neither is a forecast.
4. Regime. Price moves between origin and target in the live window, measured
   per series, so a model anchored a week back is visible as such.
5. Bias sign. Stored signed_pct_error is predicted - actual; the reporting
   convention is actual - predicted, carried in bias_pct.
6. Population, story 1.1's measure. Share of scored rows carrying percent
   error, signed bias, direction and bucket, plus the residual NULLs and the
   forecasts left unscored because no observed price existed.

The repair recomputes the columns 025 added, re-derives percent error and
direction for older rows, and never touches price_forecasts, mandi_prices or an
evaluation's prices. Without --apply the same statements run inside a
transaction that is rolled back, so the reported counts are exact and nothing
is written. Rollback is 025's down migration plus a re-run of --repair on the
restored columns.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.db import connect  # noqa: E402

# One bucket definition, the label set v_live_accuracy_by_horizon publishes.
# Kept as text here because two audits and one assertion compare against it.
BUCKET_CASE = """
        CASE
            WHEN lead_days IS NULL THEN NULL
            WHEN lead_days <= 0 THEN '0'
            WHEN lead_days <= 3 THEN '1-3'
            WHEN lead_days <= 7 THEN '4-7'
            WHEN lead_days <= 14 THEN '8-14'
            WHEN lead_days <= 30 THEN '15-30'
            ELSE '31+'
        END"""

AUDIT_SQL = {
    "live": """
        SELECT count(*) AS n,
               count(DISTINCT commodity || '|' || mandi) AS series,
               avg(pct_error) AS mean_mape,
               percentile_cont(0.5) WITHIN GROUP (ORDER BY pct_error)
                   AS median_mape,
               avg(bias_pct) AS bias_amp,
               avg(direction_correct::int) AS direction,
               count(*) FILTER (WHERE quality_flag <> 'ok') AS excluded
          FROM public.forecast_evaluations
         WHERE actual_price > 0 AND quality_flag = 'ok' AND lead_days >= 1
    """,
    "by_lead": """
        SELECT lead_days, count(*) AS n,
               round((avg(pct_error) * 100)::numeric, 2) AS mean_pct,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY pct_error)
                      * 100)::numeric, 2) AS median_pct,
               round((avg(direction_correct::int) * 100)::numeric, 1)
                   AS direction_pct,
               round((avg(bias_pct) * 100)::numeric, 2) AS bias_pct
          FROM public.forecast_evaluations
         WHERE actual_price > 0 AND quality_flag = 'ok' AND lead_days >= 1
         GROUP BY 1 ORDER BY 1
    """,
    "benchmark": """
        SELECT 'selection_folds (min of 4)' AS basis, count(*) AS series,
               round((avg(mape) * 100)::numeric, 2) AS mean_pct,
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY mape)
                      * 100)::numeric, 2) AS median_pct
          FROM public.horizon_selection
         WHERE (commodity, mandi) IN (
               SELECT DISTINCT commodity, mandi FROM public.forecast_evaluations)
        UNION ALL
        SELECT 'holdout (unseen fold)', count(*),
               round((avg(holdout_mape) * 100)::numeric, 2),
               round((percentile_cont(0.5) WITHIN GROUP (ORDER BY holdout_mape)
                      * 100)::numeric, 2)
          FROM public.model_selection
         WHERE (commodity, mandi) IN (
               SELECT DISTINCT commodity, mandi FROM public.forecast_evaluations)
    """,
    "lookahead": """
        SELECT count(*) FILTER (WHERE generated_at::date > forecast_for_date)
                   AS forecast_rows_issued_late,
               count(DISTINCT commodity || '|' || mandi)
                   FILTER (WHERE generated_at::date > forecast_for_date)
                   AS series_affected
          FROM public.price_forecasts
    """,
    "regime": """
        WITH live AS (
            SELECT commodity, mandi, forecast_for_date, origin_price,
                   actual_price
              FROM public.forecast_evaluations
             WHERE quality_flag = 'ok' AND origin_price > 0
        )
        SELECT round((percentile_cont(0.5) WITHIN GROUP
                      (ORDER BY abs(actual_price - origin_price) / origin_price)
                      * 100)::numeric, 1) AS median_move_pct,
               round((percentile_cont(0.9) WITHIN GROUP
                      (ORDER BY abs(actual_price - origin_price) / origin_price)
                      * 100)::numeric, 1) AS p90_move_pct,
               count(*) FILTER (WHERE abs(actual_price - origin_price)
                                     / origin_price > 0.5) AS series_moves_over_50pct
          FROM live
    """,
    "continuity": """
        SELECT count(*) AS series,
               count(*) FILTER (WHERE meets_continuity_slo) AS meets_slo
          FROM market_intel.v_series_continuity_sli
    """,
    "population": f"""
        SELECT count(*) AS scored_rows,
               count(*) FILTER (WHERE pct_error IS NOT NULL)
                   AS with_pct_error,
               count(*) FILTER (WHERE bias_pct IS NOT NULL) AS with_bias,
               count(*) FILTER (WHERE direction_correct IS NOT NULL)
                   AS with_direction,
               count(*) FILTER (WHERE horizon_bucket IS NOT NULL)
                   AS with_bucket,
               count(*) FILTER (WHERE pct_error IS NOT NULL
                                  AND bias_pct IS NOT NULL
                                  AND direction_correct IS NOT NULL
                                  AND horizon_bucket IS NOT NULL) AS all_four,
               count(*) FILTER (WHERE actual_arrival_date IS NULL)
                   AS missing_arrival_date
          FROM public.forecast_evaluations
    """,
    "residue": """
        SELECT count(*) FILTER (WHERE pct_error IS NULL AND actual_price > 0)
                   AS pct_error_backfillable,
               count(*) FILTER (WHERE direction_correct IS NULL
                                  AND actual_price > 0
                                  AND origin_price IS NOT NULL)
                   AS direction_backfillable,
               count(*) FILTER (WHERE pct_error IS NULL AND actual_price <= 0)
                   AS never_observable
          FROM public.forecast_evaluations
    """,
    "unscored": """
        SELECT count(*) AS past_due_forecasts,
               count(*) FILTER (WHERE e.commodity IS NULL) AS unscored
          FROM public.price_forecasts p
          LEFT JOIN public.forecast_evaluations e
            ON e.commodity = p.commodity
           AND e.mandi = p.mandi
           AND e.forecast_for_date = p.forecast_for_date
           AND e.horizon_days = p.horizon_days
           AND e.model = p.model
         WHERE p.forecast_for_date < current_date
    """,
    "bucket": f"""
        SELECT count(*) AS rows,
               count(*) FILTER (WHERE horizon_bucket IS DISTINCT FROM {BUCKET_CASE})
                   AS drift,
               (SELECT CASE WHEN generation_expression LIKE '%lead_days%'
                            THEN 'lead_days' ELSE 'horizon_days' END
                  FROM information_schema.columns
                 WHERE table_schema = 'public'
                   AND table_name = 'forecast_evaluations'
                   AND column_name = 'horizon_bucket') AS derived_from
          FROM public.forecast_evaluations
    """,
}


def _rows(cur, sql):
    cur.execute(sql)
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def audit(conn):
    out = {}
    with conn.cursor() as cur:
        for name, sql in AUDIT_SQL.items():
            out[name] = _rows(cur, sql)
    return out


def repair(conn, apply=False, commodity=None):
    """Recompute the 025 columns and re-derive missing error fields.

    Idempotent. Without `apply` everything runs inside a transaction that is
    rolled back, so the counts are what the write would do and nothing is
    written. Planner settings are SET LOCAL, so they end with that transaction.
    `commodity` scopes the repair to one commodity; the tests use it so they
    never rewrite live rows.
    """
    scope = "AND e.commodity = %(commodity)s" if commodity else ""
    params = {"commodity": commodity}
    out = {"applied": bool(apply), "commodity": commodity}
    with conn.cursor() as cur:
        try:
            cur.execute("BEGIN")
            cur.execute("SET LOCAL work_mem = '1GB'")
            cur.execute("SET LOCAL enable_nestloop = off")
            cur.execute(f"""
                WITH pf AS (
                    SELECT DISTINCT ON (commodity, mandi, forecast_for_date,
                                        horizon_days, model)
                           commodity, mandi, forecast_for_date, horizon_days, model,
                           generated_at, data_cutoff_date
                      FROM public.price_forecasts
                     WHERE forecast_for_date IS NOT NULL
                     ORDER BY commodity, mandi, forecast_for_date, horizon_days,
                              model,
                              (generated_at::date <= forecast_for_date) DESC,
                              generated_at DESC
                )
                UPDATE public.forecast_evaluations e
                   SET lead_days = COALESCE(e.forecast_for_date - pf.data_cutoff_date,
                                            e.horizon_days),
                       forecast_generated_at = pf.generated_at,
                       bias_error = e.actual_price - e.forecast_price,
                       bias_pct = CASE WHEN e.actual_price <> 0
                                       THEN (e.actual_price - e.forecast_price)
                                            / e.actual_price END,
                       quality_flag = CASE
                           WHEN pf.generated_at::date > e.forecast_for_date
                               THEN 'lookahead'
                           WHEN e.origin_price IS NULL THEN 'no_origin'
                           ELSE 'ok' END
                  FROM pf
                 WHERE pf.commodity = e.commodity
                   AND pf.mandi = e.mandi
                   AND pf.forecast_for_date = e.forecast_for_date
                   AND pf.horizon_days = e.horizon_days
                   AND pf.model = e.model
                   {scope}
            """, params)
            out["joined_to_run"] = cur.rowcount
            cur.execute(f"""
                UPDATE public.forecast_evaluations e
                   SET lead_days = COALESCE(e.lead_days, e.horizon_days),
                       bias_error = COALESCE(e.bias_error,
                                             e.actual_price - e.forecast_price),
                       bias_pct = COALESCE(e.bias_pct,
                           CASE WHEN e.actual_price <> 0
                                THEN (e.actual_price - e.forecast_price)
                                     / e.actual_price END),
                       pct_error = COALESCE(e.pct_error,
                           CASE WHEN e.actual_price > 0
                                THEN abs(e.actual_price - e.forecast_price)
                                     / e.actual_price END),
                       direction_correct = COALESCE(e.direction_correct,
                           CASE WHEN e.origin_price IS NOT NULL
                                 AND e.actual_price > 0
                                 AND e.forecast_price IS NOT NULL
                                THEN (e.actual_price >= e.origin_price)
                                     = (e.forecast_price >= e.origin_price) END),
                       quality_flag = COALESCE(e.quality_flag,
                           CASE WHEN e.origin_price IS NULL THEN 'no_origin'
                                ELSE 'ok' END)
                 WHERE (e.quality_flag IS NULL
                    OR e.lead_days IS NULL
                    OR e.bias_error IS NULL
                    OR (e.pct_error IS NULL AND e.actual_price > 0)
                    OR (e.direction_correct IS NULL AND e.origin_price IS NOT NULL
                        AND e.actual_price > 0 AND e.forecast_price IS NOT NULL))
                   {scope}
            """, params)
            out["backfilled_without_run"] = cur.rowcount
            cur.execute(f"""
                SELECT count(*) FILTER (WHERE e.pct_error IS NULL
                                          AND e.actual_price > 0),
                       count(*) FILTER (WHERE e.direction_correct IS NULL
                                          AND e.actual_price > 0
                                          AND e.origin_price IS NOT NULL)
                  FROM public.forecast_evaluations e
                 WHERE TRUE {scope}
            """, params)
            out["pct_error_still_missing"], out["direction_still_missing"] = \
                cur.fetchone()
            cur.execute("COMMIT" if apply else "ROLLBACK")
        except Exception:
            cur.execute("ROLLBACK")
            raise
    return out


def verify(conn):
    """Assertions that must hold once 025, 026 and --repair have run."""
    checks = []
    with conn.cursor() as cur:
        cur.execute("""
            SELECT count(*) FROM public.forecast_evaluations
             WHERE quality_flag = 'ok' AND lead_days < 1
        """)
        checks.append(("no_ok_row_with_lead_below_1", cur.fetchone()[0] == 0))
        cur.execute("""
            SELECT count(*) FROM public.forecast_evaluations
             WHERE bias_pct IS NOT NULL
               AND abs(bias_pct - (actual_price - forecast_price)
                       / NULLIF(actual_price, 0)) > 1e-9
        """)
        checks.append(("bias_pct_is_actual_minus_predicted", cur.fetchone()[0] == 0))
        cur.execute("""
            SELECT count(*) FROM public.forecast_evaluations
             WHERE quality_flag = 'lookahead'
               AND forecast_generated_at::date <= forecast_for_date
        """)
        checks.append(("lookahead_flag_matches_generated_at", cur.fetchone()[0] == 0))
        cur.execute("""
            SELECT count(*) FROM (
                SELECT 1 FROM public.forecast_evaluations
                 GROUP BY commodity, mandi, forecast_for_date, horizon_days, model
                HAVING count(*) > 1) d
        """)
        checks.append(("evaluation_key_is_unique", cur.fetchone()[0] == 0))
        cur.execute("""
            SELECT count(*) FROM public.v_accuracy_claim_check
             WHERE live_mean_mape IS NOT NULL AND backtest_selection_mape > 0
               AND live_over_selection < 0
        """)
        checks.append(("claim_check_ratio_is_signed", cur.fetchone()[0] == 0))
        cur.execute(f"""
            SELECT count(*) FROM public.forecast_evaluations
             WHERE horizon_bucket IS DISTINCT FROM {BUCKET_CASE}
        """)
        checks.append(("bucket_follows_true_lead", cur.fetchone()[0] == 0))
        cur.execute("""
            SELECT generation_expression
              FROM information_schema.columns
             WHERE table_schema = 'public'
               AND table_name = 'forecast_evaluations'
               AND column_name = 'horizon_bucket'
        """)
        row = cur.fetchone()
        expr = (row[0] or "") if row else ""
        checks.append(("bucket_derived_from_lead_days",
                       "lead_days" in expr and "horizon_days" not in expr))
        cur.execute("""
            SELECT count(*) FROM public.forecast_evaluations
             WHERE actual_arrival_date IS NULL
        """)
        checks.append(("every_scored_row_states_arrival_date",
                       cur.fetchone()[0] == 0))
    return checks


def name_cause(out):
    """Name the measured cause of the live-vs-backtest gap, with its query.

    Returns (key, sentence, sql_key) for the first cause the audit's own
    numbers support, or None when live error sits inside its backtest band.
    The order is the docstring's: each earlier cause changes what the later
    ones mean.
    """
    live = out["live"][0]
    if not live["n"]:
        return None
    mean = float(live["mean_mape"] or 0)
    median = float(live["median_mape"] or 0)
    benches = {str(r["basis"]).split(" ")[0]: r for r in out["benchmark"]}
    holdout = benches.get("holdout")
    holdout_mean = (float(holdout["mean_pct"]) / 100
                    if holdout and holdout["mean_pct"] is not None else None)
    if holdout_mean is None or holdout_mean <= 0:
        return None
    if mean < holdout_mean * 1.5:
        return None

    pct = lambda v: f"{float(v) * 100:.2f}%"
    if median > 0 and mean > median * 1.25:
        return ("statistic",
                f"the published live figure is a mean ({pct(mean)}) while the "
                f"backtest figure is a median ({pct(median)}); a few large "
                f"misses move the mean and not the median",
                "live")
    selection = benches.get("selection_folds")
    if (selection and selection["mean_pct"] is not None
            and float(selection["mean_pct"]) < float(holdout["mean_pct"])):
        return ("benchmark",
                f"the compared backtest number ({selection['mean_pct']}%) is the "
                f"minimum over four models on the folds that picked the winner; "
                f"the honest holdout on the same series is "
                f"{holdout['mean_pct']}%",
                "benchmark")
    la = out["lookahead"][0]
    if la["forecast_rows_issued_late"]:
        return ("population",
                f"{la['forecast_rows_issued_late']} forecast rows across "
                f"{la['series_affected']} series were issued after the date they "
                f"forecast, so part of the scored population is not a forecast",
                "lookahead")
    rg = out["regime"][0]
    if rg["p90_move_pct"] is not None and float(rg["p90_move_pct"]) > 20:
        return ("regime",
                f"prices moved {rg['p90_move_pct']}% (p90) between origin and "
                f"target in the live window, so a model anchored at the origin "
                f"is measuring a move the backtest folds rarely contained",
                "regime")
    if live["bias_amp"] is not None and abs(float(live["bias_amp"])) > mean * 0.5:
        return ("bias",
                f"signed bias is {pct(live['bias_amp'])} against a "
                f"{pct(mean)} error, so the model is systematically off rather "
                f"than noisy",
                "live")
    return ("unclassified",
            "live error leaves its backtest band but no single measured cause "
            "explains it; the by-lead table is the place to look next",
            "by_lead")


def print_audit(out, show_sql=False):
    live = out["live"][0]
    print("== live accuracy (scored rows only) ==")
    print(f"  n={live['n']}  series={live['series']}  excluded={live['excluded']}")
    pct = lambda v: "n/a" if v is None else f"{float(v) * 100:.2f}%"
    print(f"  mean MAPE {pct(live['mean_mape'])}   median APE {pct(live['median_mape'])}")
    print(f"  bias (actual - predicted) {pct(live['bias_amp'])}"
          f"   direction {pct(live['direction'])}")

    print("\n== by true lead (days from the issuing run's data cutoff) ==")
    for r in out["by_lead"]:
        print(f"  lead {r['lead_days']:>2}: n={r['n']:<4} mean {r['mean_pct']:>6}%"
              f" median {r['median_pct']:>6}%  direction {r['direction_pct']}%"
              f"  bias {r['bias_pct']}%")

    print("\n== backtest benchmark on the same series ==")
    for r in out["benchmark"]:
        mean = "n/a" if r["mean_pct"] is None else f"{r['mean_pct']}%"
        median = "n/a" if r["median_pct"] is None else f"{r['median_pct']}%"
        print(f"  {r['basis']:<28} series={r['series']:<5}"
              f" mean {mean}  median {median}")

    la = out["lookahead"][0]
    print(f"\n== look-ahead rows in price_forecasts: {la['forecast_rows_issued_late']}"
          f" across {la['series_affected']} series ==")

    rg = out["regime"][0]
    print(f"== price move origin->target: median {rg['median_move_pct']}%"
          f"  p90 {rg['p90_move_pct']}%"
          f"  series over 50%: {rg['series_moves_over_50pct']} ==")

    ct = out["continuity"][0]
    print(f"== continuity SLI: {ct['meets_slo']}/{ct['series']} series at"
          f" >= 24 of 26 months ==")

    pop = out["population"][0]
    res = out["residue"][0]
    uns = out["unscored"][0]
    share = ((pop["all_four"] / pop["scored_rows"])
             if pop["scored_rows"] else None)
    print("\n== four-field population (OKR-2) ==")
    print(f"  scored rows {pop['scored_rows']}")
    print(f"  carrying percent error {pop['with_pct_error']}"
          f"   bias {pop['with_bias']}"
          f"   direction {pop['with_direction']}"
          f"   bucket {pop['with_bucket']}")
    print(f"  carrying all four: {pop['all_four']}"
          f" ({'n/a' if share is None else f'{share * 100:.2f}%'})")
    print(f"  residual NULLs: pct_error {pop['scored_rows'] - pop['with_pct_error']}"
          f"  direction {pop['scored_rows'] - pop['with_direction']}"
          f"  bucket {pop['scored_rows'] - pop['with_bucket']}")
    print(f"  backfillable from observed prices: pct_error"
          f" {res['pct_error_backfillable']}"
          f"  direction {res['direction_backfillable']}"
          f"  (never observable: {res['never_observable']})")
    print(f"  unscored past-due forecasts: {uns['unscored']}"
          f" of {uns['past_due_forecasts']} -- counted as unscored, not as"
          f" zero error")
    print(f"  arrival date stated on every row:"
          f" {'yes' if not pop['missing_arrival_date'] else 'NO'}"
          f" (missing {pop['missing_arrival_date']})")

    bk = out["bucket"][0]
    print(f"\n== horizon bucket ==")
    print(f"  derived from {bk['derived_from']}"
          f"   rows disagreeing with the true-lead bucket: {bk['drift']}")
    if bk["derived_from"] != "lead_days" or bk["drift"]:
        print("  run db/migrations/026_evaluation_bucket_from_lead.up.sql"
              " to put the bucket on the true lead")

    cause = name_cause(out)
    print("\n== divergence: named cause ==")
    if cause is None:
        print("  live error sits inside its backtest band; no cause named")
    else:
        key, sentence, sql_key = cause
        print(f"  {key}: {sentence}")
        print(f"  reproducing query:")
        for line in AUDIT_SQL[sql_key].strip().splitlines():
            print(f"    {line.strip()}")

    if show_sql:
        print("\n== audit queries ==")
        for name, sql in AUDIT_SQL.items():
            print(f"\n-- {name}")
            print(sql.strip())


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repair", action="store_true",
                    help="recompute 025 columns and missing error fields")
    ap.add_argument("--apply", action="store_true",
                    help="commit the repair; without it the repair is a dry run")
    ap.add_argument("--verify", action="store_true", help="run assertions")
    ap.add_argument("--show-sql", action="store_true",
                    help="print every audit query")
    ap.add_argument("--json", help="write the audit as JSON")
    args = ap.parse_args()

    conn = connect()
    try:
        if args.repair:
            print(json.dumps(repair(conn, apply=args.apply), indent=2))
            if not args.apply:
                print("\nDRY RUN -- nothing written."
                      " Re-run with --repair --apply to write.")
        if args.verify:
            checks = verify(conn)
            for name, ok in checks:
                print(f"  {'PASS' if ok else 'FAIL'}  {name}")
            failed = [n for n, ok in checks if not ok]
            if failed:
                print(f"\n{len(failed)} assertion(s) failed")
                return 1
        out = audit(conn)
        print_audit(out, show_sql=args.show_sql)
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(out, fh, indent=2, default=str)
            print(f"\nwritten {args.json}")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
