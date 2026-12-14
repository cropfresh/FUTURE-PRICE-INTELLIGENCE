"""Shared daily price-series loader — the single source of truth.

Both the serving engine (app.forecasting.engine) and the backtests
(scripts/backtest.py, scripts/backtest_horizons.py) load series through this
module so backtest scores and live forecasts describe the same data.

Aggregation rule (docs/forecast/backtest_methodology.md):
  - FPI_AGG_METHOD=vwap_auto (default): when arrivals_tonnes is present and
    positive for a (pair, date), the day's price is the volume-weighted
    average of modal_price; otherwise the plain average of modal_price.
  - FPI_AGG_METHOD=mean | median | min forces the simple aggregate.
  - Zero/NULL modal prices are dropped (missing data, not free produce).
"""
from app.config import env

AGG_METHOD = env("FPI_AGG_METHOD", "vwap_auto")

_DESCRIPTION = {
    "vwap_auto": "vwap_with_mean_fallback",
    "mean": "mean_modal_price",
    "median": "median_modal_price",
    "min": "min_modal_price",
}


def describe_method() -> str:
    return _DESCRIPTION.get(AGG_METHOD, AGG_METHOD)


_PRICE_EXPR = """
    CASE
      WHEN %(m)s = 'min' THEN d.min_modal
      WHEN %(m)s = 'median' THEN d.med_modal
      WHEN %(m)s = 'vwap_auto' AND d.w_sum > 0 THEN d.w_price / d.w_sum
      ELSE d.avg_modal
    END
"""


def _has_arrivals(cur) -> bool:
    """arrivals_tonnes is optional (not in DATA-MODEL); weight only when present."""
    cur.execute(
        """SELECT exists (
               SELECT 1 FROM information_schema.columns
               WHERE table_schema = 'market_intel'
                 AND table_name = 'mandi_prices'
                 AND column_name = 'arrivals_tonnes')"""
    )
    return cur.fetchone()[0]


def _weight_exprs(cur) -> tuple[str, str]:
    """SQL for the optional arrival weights; zero when the column is absent."""
    if _has_arrivals(cur):
        return ("sum(CASE WHEN arrivals_tonnes > 0 THEN arrivals_tonnes END)",
                "sum(modal_price * CASE WHEN arrivals_tonnes > 0 THEN arrivals_tonnes END)")
    return ("0::numeric", "0::numeric")


def load_daily_series(cur, commodity: str, mandi: str):
    """Return (dates, prices, per-day record counts); prices are float."""
    w_sum, w_price = _weight_exprs(cur)
    sql = (_PRICE_EXPR.replace("%(m)s", "%s"))
    cur.execute(
        f"""SELECT d.arrival_date, {sql}::float, d.record_count
            FROM (
                SELECT arrival_date,
                       avg(modal_price) AS avg_modal,
                       min(modal_price) AS min_modal,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS med_modal,
                       {w_sum} AS w_sum,
                       {w_price} AS w_price,
                       count(*) AS record_count
                FROM market_intel.mandi_prices
                WHERE commodity_name = %s AND market_name = %s
                  AND modal_price IS NOT NULL AND modal_price > 0
                GROUP BY arrival_date
            ) AS d
            WHERE {sql} IS NOT NULL
            ORDER BY d.arrival_date""",
        (AGG_METHOD, AGG_METHOD, AGG_METHOD, commodity, mandi,
         AGG_METHOD, AGG_METHOD, AGG_METHOD),
    )
    rows = cur.fetchall()
    return [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]


def load_series_until(cur, commodity: str, mandi: str, as_of):
    """Leakage-safe series: observations with arrival_date <= as_of only.

    Every feature builder and every model in the multi-horizon engine goes
    through this function. `as_of` is the origin date; a row dated after it can
    never reach a feature, which is the rule the whole redesign is held to.
    """
    dates, prices, counts = load_daily_series(cur, commodity, mandi)
    keep = [i for i, d in enumerate(dates) if d <= as_of]
    return ([dates[i] for i in keep], [prices[i] for i in keep],
            [counts[i] for i in keep])


def load_last_observed(cur, commodity: str, mandi: str, on_or_before,
                       max_lookback_days: int = 60):
    """(observed_date, price) of the last observation at or before a date.

    Returns None when the series has no observation inside the lookback
    window — the caller must then treat the baseline as unknown rather than
    reach further back, which is what turned a 7-month hole into an April
    price in December.
    """
    dates, prices, _ = load_series_until(cur, commodity, mandi, on_or_before)
    if not dates:
        return None
    obs_date, price = dates[-1], prices[-1]
    if (on_or_before - obs_date).days > max_lookback_days:
        return None
    return obs_date, price


def gap_stats(dates, as_of) -> dict:
    """Freshness of a series at an origin date, without inventing prices.

    `gap_age_days` is calendar days since the last observation (0 = observed on
    the origin date). `obs_30d` / `obs_90d` count distinct observation days, so
    a sparse series is visible as sparse instead of masquerading as daily.
    """
    import datetime as _dt

    if isinstance(as_of, _dt.datetime):
        as_of = as_of.date()
    before = [d for d in dates if d <= as_of]
    if not before:
        return {"gap_age_days": None, "obs_30d": 0, "obs_90d": 0,
                "first_date": None, "last_date": None, "n_obs": 0}
    last = before[-1]
    return {
        "gap_age_days": (as_of - last).days,
        "obs_30d": sum(1 for d in before if (as_of - d).days < 30),
        "obs_90d": sum(1 for d in before if (as_of - d).days < 90),
        "first_date": before[0],
        "last_date": last,
        "n_obs": len(before),
    }


def load_daily_actuals(cur, for_date) -> dict[tuple[str, str], float]:
    """Return {(commodity, mandi): price} for one date, using the same
    aggregation rule as load_daily_series (so a forecast is judged against
    exactly the series it was fitted on)."""
    w_sum, w_price = _weight_exprs(cur)
    sql = (_PRICE_EXPR.replace("%(m)s", "%s"))
    cur.execute(
        f"""SELECT d.commodity, d.mandi, {sql}::float
            FROM (
                SELECT commodity_name AS commodity, market_name AS mandi,
                       avg(modal_price) AS avg_modal,
                       min(modal_price) AS min_modal,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS med_modal,
                       {w_sum} AS w_sum,
                       {w_price} AS w_price
                FROM market_intel.mandi_prices
                WHERE arrival_date = %s
                  AND modal_price IS NOT NULL AND modal_price > 0
                GROUP BY commodity_name, market_name
            ) AS d
            WHERE {sql} IS NOT NULL""",
        (AGG_METHOD, AGG_METHOD, AGG_METHOD, for_date,
         AGG_METHOD, AGG_METHOD, AGG_METHOD),
    )
    return {(r[0], r[1]): float(r[2]) for r in cur.fetchall()}
