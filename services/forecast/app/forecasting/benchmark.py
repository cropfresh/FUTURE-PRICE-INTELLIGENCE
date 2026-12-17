"""Calendar-time benchmark for the seven direct horizon models (story 3.1).

Folds split on calendar time (REQ-20): fold origins are calendar month ends,
every fold trains only on observations dated on or before its own origin, so
no fold crosses the origin. The evaluated set per horizon is chosen by the
continuity bar — a top-200 series (market_intel.continuity_sli_top200)
qualifies when it covers 24 of the last 26 months, or when every missing
window month is fully covered by verified upstream-gap intervals
(market_intel.calendar_gaps, gap_class = 'upstream_gap'); every excluded
series is named with its reason. A horizon evaluated on fewer series than
the continuity bar requires fails the run and names the horizon.

Each horizon is scored as a paired comparison: the direct LightGBM model
against naive and seasonal_naive (baselines.models, reused verbatim) on
identical (series, fold) rows with exact-date actuals — no forward fill, and
a row is scored for all models or none (paired fairness).

INV-9: benchmark memory/planner settings are applied with SET LOCAL inside
the benchmark transaction, so they revert when it closes.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import statistics
from dataclasses import dataclass
from psycopg import sql

from baselines import models as baselines
from app.forecasting import series as series_store
from app.forecasting.horizons import (
    MIN_SERIES_OBS,
    SUPPORTED_HORIZONS,
    HorizonEngine,
    InsufficientHistory,
    require_horizon,
    series_until,
)

MONTHS_IN_WINDOW = 26
MONTHS_REQUIRED = 24

# model-portfolio.md section 3: a series whose actual price falls below the
# minimum scoring price is excluded from the percentage-error aggregate and
# counted separately.
MIN_SCORING_PRICE = 1.0

MAX_FOLDS = 12
DIRECT = "direct_lgbm"
BASELINES = ("naive", "seasonal_naive")
MODEL_NAMES = (DIRECT,) + BASELINES
DEFAULT_WORK_MEM = "256MB"


class ContinuityBarError(RuntimeError):
    """A horizon's evaluated set fell below the continuity bar (REQ-20)."""

    def __init__(self, failures):
        self.failures = failures
        parts = []
        for f in failures:
            msg = (f"horizon {f['horizon']}-day evaluated set "
                   f"({f['evaluated']} of {f['required']} qualified series) "
                   "is below the continuity bar")
            if f["missing"]:
                msg += ("; not evaluated: "
                        + ", ".join(f["missing"]))
            parts.append(msg)
        super().__init__("build failed below the continuity bar — "
                         + "; ".join(parts))


@dataclass(frozen=True)
class SeriesKey:
    state_name: str
    district_name: str
    market_name: str
    commodity_name: str

    def label(self) -> str:
        return (f"{self.state_name} | {self.district_name} | "
                f"{self.market_name} | {self.commodity_name}")


# ---------------------------------------------------------------- calendar

def month_start(day: dt.date) -> dt.date:
    return day.replace(day=1)


def month_end(day: dt.date) -> dt.date:
    nxt = month_start(day)
    nxt = add_months(nxt, 1)
    return nxt - dt.timedelta(days=1)


def add_months(month_start_day: dt.date, n: int) -> dt.date:
    total = month_start_day.year * 12 + month_start_day.month - 1 + n
    return dt.date(total // 12, total % 12 + 1, 1)


def window_months(first_month: dt.date, last_month: dt.date) -> list[dt.date]:
    out, cur = [], first_month
    while cur <= last_month:
        out.append(cur)
        cur = add_months(cur, 1)
    return out


def month_end_folds(last_date: dt.date, count: int = MAX_FOLDS) -> list[dt.date]:
    """Up to `count` calendar month-end origins at or before `last_date`.

    Calendar-time folds (REQ-20): origins are month boundaries, not row
    counts; the most recent `count` month ends are used.
    """
    end = month_end(last_date)
    if end > last_date:
        end = month_start(last_date) - dt.timedelta(days=1)
    out = []
    cur = end
    for _ in range(count):
        out.append(cur)
        cur = month_start(cur) - dt.timedelta(days=1)
    return sorted(out)


# ---------------------------------------------------- continuity bar (pure)

def _days_covered(lo: dt.date, hi: dt.date, intervals) -> bool:
    day = lo
    while day <= hi:
        if not any(s <= day <= e for s, e in intervals):
            return False
        day += dt.timedelta(days=1)
    return True


def qualify_series(present_months, gap_intervals, window_first, window_last,
                   as_of):
    """(qualified, reason) for one series under the continuity bar.

    present_months — month-start dates with >= 1 arrival in the window.
    gap_intervals — verified upstream-gap (start, end) date pairs.
    A missing month's required days run from its first day to
    min(month_end, as_of): days after `as_of` have not happened yet.
    """
    months = window_months(window_first, window_last)
    present = len([m for m in months if m in present_months])
    if present >= MONTHS_REQUIRED:
        return True, f"meets the bar: {present}/{len(months)} months present"
    missing = [m for m in months if m not in present_months]
    uncovered = []
    for m in missing:
        lo, hi = m, min(month_end(m), as_of)
        if lo > hi:
            continue
        if not _days_covered(lo, hi, gap_intervals):
            uncovered.append(m.isoformat())
    if not uncovered:
        return True, (f"all {len(missing)} missing month(s) covered by "
                      "verified upstream gaps")
    return False, (f"{present}/{len(months)} months present; missing months "
                   f"not covered by verified upstream gap: "
                   f"{', '.join(uncovered)}")


def enforce_bar(evaluated_by_horizon, qualified_labels):
    """Fail with the horizon named when a horizon is below the bar (REQ-20).

    evaluated_by_horizon — {horizon: sorted series labels with >= 1 scored
    row}; evaluated sets are subsets of the qualified set, so a horizon is on
    the bar only when every qualified series was evaluated on it.
    """
    failures = []
    for horizon in SUPPORTED_HORIZONS:
        if horizon not in evaluated_by_horizon:
            continue
        evaluated = evaluated_by_horizon[horizon]
        missing = [s for s in qualified_labels if s not in evaluated]
        if len(evaluated) == 0 or missing:
            failures.append({
                "horizon": horizon,
                "evaluated": len(evaluated),
                "required": len(qualified_labels),
                "missing": missing,
            })
    if failures:
        raise ContinuityBarError(failures)


# ------------------------------------------------------------- DB loaders

def continuity_window(cur):
    """(first_month, last_month, as_of) matching v_series_continuity_sli."""
    cur.execute("SELECT max(arrival_date) FROM market_intel.mandi_prices")
    as_of = cur.fetchone()[0]
    last_month = month_start(as_of)
    first_month = add_months(last_month, -(MONTHS_IN_WINDOW - 1))
    return first_month, last_month, as_of


def load_top200(cur) -> list[SeriesKey]:
    cur.execute(
        """SELECT state_name, district_name, market_name, commodity_name
             FROM market_intel.continuity_sli_top200 ORDER BY rank""")
    return [SeriesKey(*row) for row in cur.fetchall()]


def load_window_months(cur, window_first: dt.date) -> dict[SeriesKey, set]:
    """Present month starts per top-200 series inside the window."""
    cur.execute(
        """WITH top AS (
               SELECT state_name, district_name, market_name, commodity_name
                 FROM market_intel.continuity_sli_top200
           )
           SELECT t.commodity_name, t.state_name, t.district_name,
                  t.market_name,
                  array_agg(DISTINCT date_trunc('month', p.arrival_date)::date)
                    AS months
             FROM market_intel.mandi_prices p
             JOIN top t
               ON p.commodity_name = t.commodity_name
              AND p.state_name = t.state_name
              AND p.district_name = t.district_name
              AND p.market_name = t.market_name
            WHERE p.arrival_date >= %s
            GROUP BY 1, 2, 3, 4""",
        (window_first,))
    out = {}
    for commodity, state, district, market, months in cur.fetchall():
        out[SeriesKey(state, district, market, commodity)] = set(months or [])
    return out


def load_gap_intervals(cur, key: SeriesKey) -> list:
    """Verified upstream-gap (start, end) pairs for one series."""
    cur.execute(
        """SELECT gap_start, gap_end
             FROM market_intel.calendar_gaps
            WHERE gap_class = 'upstream_gap'
              AND commodity_name = %s AND state_name = %s
              AND district_name = %s AND market_name = %s""",
        (key.commodity_name, key.state_name, key.district_name,
         key.market_name))
    return cur.fetchall()


def load_series(cur, key: SeriesKey):
    """(dates, prices) for one series, aggregated exactly like
    app.forecasting.series.load_daily_series but keyed on all four names."""
    w_sum, w_price = series_store._weight_exprs(cur)
    expr = series_store._PRICE_EXPR.replace("%(m)s", "%s")
    agg = series_store.AGG_METHOD
    cur.execute(
        f"""SELECT d.arrival_date, {expr}::float
              FROM (
                  SELECT arrival_date,
                         avg(modal_price) AS avg_modal,
                         min(modal_price) AS min_modal,
                         percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS med_modal,
                         {w_sum} AS w_sum,
                         {w_price} AS w_price
                    FROM market_intel.mandi_prices
                   WHERE commodity_name = %s AND state_name = %s
                     AND district_name = %s AND market_name = %s
                     AND modal_price IS NOT NULL AND modal_price > 0
                   GROUP BY arrival_date
              ) AS d
             WHERE {expr} IS NOT NULL
             ORDER BY d.arrival_date""",
        (agg, agg, agg, key.commodity_name, key.state_name, key.district_name,
         key.market_name, agg, agg, agg))
    rows = cur.fetchall()
    return [r[0] for r in rows], [float(r[1]) for r in rows]


@contextlib.contextmanager
def benchmark_session(conn, work_mem: str = DEFAULT_WORK_MEM):
    """INV-9: memory/planner settings scoped to the benchmark step only.

    SET LOCAL reverts at transaction end; nothing session-level is touched.
    """
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(sql.SQL("SET LOCAL work_mem = {}")
                        .format(sql.Literal(work_mem)))
            cur.execute("SET LOCAL statement_timeout = 0")
        yield


# --------------------------------------------------------------- scoring

def score_series(label, dates, prices, folds, horizons=SUPPORTED_HORIZONS):
    """Paired rows for one series: {horizon, origin, target, actual, preds}.

    A row exists only when the direct model fitted, every baseline produced a
    prediction, and the actual at origin + horizon exists exactly — so all
    models are scored on identical points (paired fairness, no forward fill).
    """
    by_date = dict(zip(dates, prices))
    rows = []
    for origin in folds:
        train_d, train_p = series_until(dates, prices, origin)
        pairs = list(zip(train_d, train_p))
        for horizon in horizons:
            require_horizon(horizon)
            target = origin + dt.timedelta(days=horizon)
            actual = by_date.get(target)
            if actual is None:
                continue
            try:
                engine = HorizonEngine(horizon).fit(dates, prices,
                                                    origin=origin)
                direct = engine.predict(dates, prices, origin)
            except InsufficientHistory:
                continue
            preds = {DIRECT: direct}
            for base in BASELINES:
                pred = baselines.predict(base, pairs, origin, horizon)
                if pred is None:
                    preds = None
                    break
                preds[base] = float(pred)
            if preds is None:
                continue
            rows.append({"series": label, "horizon": horizon,
                         "origin": origin, "target": target,
                         "actual": float(actual), "preds": preds})
    return rows


def summarize(rows):
    """Per-horizon per-model percentage-error stats over the paired rows.

    MAPE (median + mean), MAE and bias; rows whose actual falls below
    MIN_SCORING_PRICE are excluded from the percentage-error aggregate and
    counted as degenerate (model-portfolio.md section 3).
    """
    out = {}
    for horizon in SUPPORTED_HORIZONS:
        hrows = [r for r in rows if r["horizon"] == horizon]
        if not hrows:
            continue
        degenerate = [r for r in hrows if r["actual"] < MIN_SCORING_PRICE]
        scored = [r for r in hrows if r["actual"] >= MIN_SCORING_PRICE]
        per_model = {}
        for model in MODEL_NAMES:
            apes, errs = [], []
            for r in scored:
                a, p = r["actual"], r["preds"][model]
                apes.append(abs(p - a) / a)
                errs.append(p - a)
            per_model[model] = {
                "mape_median_pct": statistics.median(apes) * 100 if apes else None,
                "mape_mean_pct": statistics.fmean(apes) * 100 if apes else None,
                "mae": statistics.fmean(abs(e) for e in errs) if errs else None,
                "bias_pct": (statistics.fmean(
                    (r["preds"][model] - r["actual"]) / r["actual"]
                    for r in scored) * 100 if scored else None),
                "n_points": len(scored),
            }
        out[horizon] = {
            "models": per_model,
            "n_rows": len(hrows),
            "n_degenerate": len(degenerate),
        }
    return out


def build_report(rows, folds, qualified_labels, excluded, horizons=SUPPORTED_HORIZONS):
    """Assemble the benchmark report; enforces the continuity bar."""
    evaluated = {}
    for horizon in horizons:
        evaluated[horizon] = sorted({r["series"] for r in rows
                                     if r["horizon"] == horizon})
    enforce_bar(evaluated, qualified_labels)
    degenerate_series = sorted({r["series"] for r in rows
                                if r["actual"] < MIN_SCORING_PRICE})
    return {
        "folds": [d.isoformat() for d in folds],
        "qualified": list(qualified_labels),
        "excluded": excluded,
        "degenerate_series": degenerate_series,
        "evaluated": {str(h): v for h, v in evaluated.items()},
        "metrics": {str(h): m for h, m in summarize(rows).items()},
    }


def run(conn, *, max_folds: int = MAX_FOLDS,
        horizons=SUPPORTED_HORIZONS, progress=None) -> dict:
    """Full benchmark on the live read-only connection.

    Qualifies the top-200 series by the continuity bar, loads each qualified
    series, scores all horizons on identical calendar folds, and returns the
    report (build_report enforces the bar). The connection is used read-only;
    memory/planner settings are SET LOCAL (INV-9).
    """
    for horizon in horizons:
        require_horizon(horizon)
    with benchmark_session(conn):
        with conn.cursor() as cur:
            window_first, window_last, as_of = continuity_window(cur)
            keys = load_top200(cur)
            months = load_window_months(cur, window_first)
            qualified, excluded = [], []
            for key in keys:
                present = months.get(key, set())
                present_count = len([m for m in
                                     window_months(window_first, window_last)
                                     if m in present])
                if present_count < MONTHS_REQUIRED:
                    gaps = load_gap_intervals(cur, key)
                else:
                    gaps = []
                ok, reason = qualify_series(present, gaps, window_first,
                                            window_last, as_of)
                if ok:
                    qualified.append(key)
                else:
                    excluded.append({"series": key.label(), "reason": reason})
                if progress:
                    progress(key.label(), ok)
            folds = month_end_folds(as_of, max_folds)
            rows = []
            for key in list(qualified):
                dates, prices = load_series(cur, key)
                if len(dates) < MIN_SERIES_OBS:
                    excluded.append({
                        "series": key.label(),
                        "reason": (f"{len(dates)} observations < minimum "
                                   f"history {MIN_SERIES_OBS}"),
                    })
                    qualified.remove(key)
                    continue
                label = key.label()
                rows.extend(score_series(label, dates, prices, folds,
                                         horizons))
    return build_report(rows, folds, [k.label() for k in qualified], excluded,
                        horizons)
