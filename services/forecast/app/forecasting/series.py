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
               WHERE table_schema = 'public'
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
                FROM mandi_prices
                WHERE commodity = %s AND mandi = %s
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


def load_daily_actuals(cur, for_date) -> dict[tuple[str, str], float]:
    """Return {(commodity, mandi): price} for one date, using the same
    aggregation rule as load_daily_series (so a forecast is judged against
    exactly the series it was fitted on)."""
    w_sum, w_price = _weight_exprs(cur)
    sql = (_PRICE_EXPR.replace("%(m)s", "%s"))
    cur.execute(
        f"""SELECT d.commodity, d.mandi, {sql}::float
            FROM (
                SELECT commodity, mandi,
                       avg(modal_price) AS avg_modal,
                       min(modal_price) AS min_modal,
                       percentile_cont(0.5) WITHIN GROUP (ORDER BY modal_price) AS med_modal,
                       {w_sum} AS w_sum,
                       {w_price} AS w_price
                FROM mandi_prices
                WHERE arrival_date = %s
                  AND modal_price IS NOT NULL AND modal_price > 0
                GROUP BY commodity, mandi
            ) AS d
            WHERE {sql} IS NOT NULL""",
        (AGG_METHOD, AGG_METHOD, AGG_METHOD, for_date,
         AGG_METHOD, AGG_METHOD, AGG_METHOD),
    )
    return {(r[0], r[1]): float(r[2]) for r in cur.fetchall()}
