"""Serving/backtest pair selection.

The daily job and the backtest both need the busiest pairs that can actually
be forecast. Counting raw rows is misleading: a new mandi with many varieties
but a handful of arrival dates can crowd out pairs with months of history.
Count distinct arrival days instead, and require enough history for the
backtest (MIN_TRAIN 30 + HORIZON 7 in scripts/backtest.py).
"""

MIN_DAYS = 37


def top_pairs(cur, limit: int, commodity: str | None = None,
              recent_days: int | None = None) -> list[tuple]:
    """Return [(commodity, mandi, recent_days)] ranked by recent activity."""
    where = ["modal_price IS NOT NULL", "modal_price > 0"]
    params: list = []
    if commodity:
        where.append("commodity = %s")
        params.append(commodity)
    recent = "true"
    if recent_days:
        recent = (f"arrival_date >= current_date - interval "
                  f"'{int(recent_days)} days'")
    cond = " AND ".join(where)
    cur.execute(
        f"""SELECT commodity_name AS commodity, market_name AS mandi,
                   count(DISTINCT arrival_date) FILTER (WHERE {recent})
                       AS recent_days
            FROM market_intel.mandi_prices
            WHERE {cond}
            GROUP BY 1, 2
            HAVING count(DISTINCT arrival_date) >= {MIN_DAYS}
               AND count(DISTINCT arrival_date) FILTER (WHERE {recent}) > 0
            ORDER BY recent_days DESC, count(DISTINCT arrival_date) DESC
            LIMIT %s""",
        params + [limit],
    )
    return cur.fetchall()
