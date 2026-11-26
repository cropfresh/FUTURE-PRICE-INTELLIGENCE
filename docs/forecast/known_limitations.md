# Known limitations

**STATUS:** APPROVED (documents only)
**LAST UPDATED:** 2026-11-25

Read this before trusting any forecast.

1. **The upstream data has holes that cannot be filled.** Prices stop on
   2026-04-21 and resume 2026-11-25; the Apr–Nov 2026 window does not exist
   in either upstream source (see data_quality_runbook.md). Models trained
   across the gap are missing seven months of recent history.
2. **Most pairs cannot be validated.** Only pairs with ≥ 90 days of daily
   history get a backtest. Everything else is served, if at all, as
   UNTESTED.
3. **The naive baseline is strong.** Mandi prices are close to a random
   walk. Any model whose MAPE does not beat "tomorrow = today" is not useful,
   however impressive the raw MAPE looks. Many pairs do not beat it.
4. **Live accuracy is not yet measured over a long window.** Live monitoring
   started 2026-11-25; the backtest numbers are the only evidence until
   ~2–4 weeks of `forecast_actuals` accumulate.
5. **Aggregation hides intra-day dispersion.** A mandi-day with many rows at
   2x-different prices becomes one number; the spread is real market
   information the forecast does not capture.
6. **Forecasts are estimates, not advice.** They are based on historical
   mandi prices and may be inaccurate. Do not use them as the sole basis for
   buying, selling, or storage decisions. This disclaimer is in the API
   response and on the dashboard.
7. **Dev credentials are dev-only.** Passwords in `.env.example` /
   docker-compose defaults are for local development; production secrets
   must be supplied per deployment (deployment_runbook.md).
8. **Redis and MLflow are planned, not implemented** (see
   docs/market-intelligence/01-TECH-STACK.md).
