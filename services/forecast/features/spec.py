"""Single source of truth for the Phase 2 feature store.

Every feature column in features.price_features is declared here with its
group, dtype, definition, window, latest allowed input date and null policy.
build.py composes SQL column lists from it, metadata.py writes
features.feature_metadata from it, and tests/test_features.py locks the DDL
to it.

Data foundation (Phase 1): prices and keys come from
public.daily_mandi_price_aggregates keyed by the Phase 1 masters
(commodity_master / state_master / district_master / mandi_master). The
aggregates already resolve duplicates (median of the day's rows) and carry
the canonical ids, so the feature build never re-resolves names.

Leakage contract (the Phase 2 critical rule):

    A feature row for price_date = T may read only source rows with
    arrival_date <= T - AS_OF_LAG (default T - 1).

Consequences encoded below:
- Price-history features are anchored at T-1, never at T: the row's own
  modal_price is the label and is never an input.
- Rolling windows are TRAILING over observed rows only (RANGE frames on a
  day integer, [T-w, T-1]) — never centred, never full-dataset statistics.
- Calendar features are pure functions of T; crop and festival calendars
  and mandi geometry are published in advance (seeded tables).
- Arrivals are read from daily_mandi_price_aggregates.arrival_quantity;
  this feed carries none, so columns stay NULL with an explicit missing
  flag rather than fabricated values.
- Weather is read from features.weather_daily at obs_date <= T-1 (the
  district row wins when one exists, else the state row of the mandi's
  state); seasonal cumulatives come from features.v_weather_seasonal as of
  the latest obs_date <= T-1, anomalies only from strictly prior years.
  Columns with no agreed source or threshold (rh_mean_pct, rain_growing_mm,
  rain_harvest_mm, extreme_rain_flag, extreme_heat_flag) stay NULL.
- Futures are read from features.futures_daily through the explicit
  features.futures_commodity_map code map, at trade_date <= T-1 only; an
  unmapped commodity gets futures_present = false and NULL columns.
"""

FEATURE_VERSION = "v4"

# Origin lag for every price/weather/futures source (REQ-19): a feature row
# for origin T may only carry source dates <= T - AS_OF_LAG_DAYS. The build
# reads with this lag and the leakage gate audits what it read against it.
AS_OF_LAG_DAYS = 1

# A feature row at price_date = T may read source rows with
# arrival_date <= T - AS_OF_LAG. 1 = features never see the label's own day.
AS_OF_LAG = 1

# Exact-date price lags (days back from T, read at arrival_date = T - k).
LAG_DAYS = (1, 2, 3, 7, 14, 21, 30, 90, 365)

# Trailing rolling windows -> minimum observed rows for mean/median/min/max.
# std additionally needs >= 2 observed rows (sample stddev is NULL otherwise).
ROLL_WINDOWS = {7: 3, 14: 5, 30: 10, 90: 30, 365: 60}
STD_WINDOWS = (7, 30, 90)
ROLL_MEDIAN_WINDOWS = (7, 14, 30)

# State-pooled rolling windows (over all mandis of the commodity+state).
STATE_ROLL_WINDOWS = {7: 3, 30: 10}
# Baseline frame for the state return: window -> (from, to, min observations),
# i.e. [T-from, T-to] trailing, immediately before the matching roll window.
STATE_BASE_WINDOWS = {
    7: {"lag_from": 14, "lag_to": 8, "min_periods": 3},
    30: {"lag_from": 60, "lag_to": 31, "min_periods": 10},
}

# Festival features.
FESTIVAL_LOOKAHEAD_DAYS = 30   # days_to_next_festival NULL when none within
FESTIVAL_FLAG_DAYS = 3         # +/- window for the boolean festival flags
FESTIVAL_EDGE_DAYS = 7         # explicit lead (T..T+7) / lag (T-7..T) window

# Mandi neighbour graph.
NEIGHBOUR_K = 5
NEIGHBOUR_MAX_KM = 150

# Annual Fourier period for seasonality.
FOURIER_PERIOD_DAYS = 365.25

# Indian financial year starts in April.
FY_START_MONTH = 4

_T = "T"  # the row's own price_date

_NULL_POLICY_FILL = "NULL when the exact source date is missing; never filled"
_NULL_POLICY_MINP = "NULL when observed rows in window < min_periods; otherwise computed from observed rows only"


def _g(name, group, dtype, definition, latest_input, null_policy=_NULL_POLICY_FILL, window=None):
    return {
        "name": name,
        "group": group,
        "dtype": dtype,
        "definition": definition,
        "window": window,
        "latest_input_date": latest_input,
        "null_policy": null_policy,
    }


def _price_history():
    specs = []
    for k in LAG_DAYS:
        specs.append(_g(
            f"price_lag_{k}d", "price_history", "numeric",
            f"modal_price observed exactly {k} day(s) before T (arrival_date = T-{k}).",
            f"T-{k}",
        ))
    specs += [
        _g("last_known_price", "price_history", "numeric",
           "Most recent observed modal_price on or before T-1 (gap handle).", "T-1"),
        _g("days_since_last_obs", "price_history", "integer",
           "T minus the date of the most recent observation on or before T-1; "
           "makes gaps visible to the model instead of hiding them.", "T-1"),
    ]
    for w, minp in ROLL_WINDOWS.items():
        rng = f"[T-{w}d, T-1] trailing over observed rows"
        specs.append(_g(
            f"roll_mean_{w}d", "price_history", "numeric",
            f"Mean modal_price over {rng}.", "T-1", _NULL_POLICY_MINP, rng,
        ))
    for w in ROLL_MEDIAN_WINDOWS:
        rng = f"[T-{w}d, T-1] trailing over observed rows"
        specs.append(_g(
            f"roll_median_{w}d", "price_history", "numeric",
            f"Median modal_price over {rng}; robust to single-day spikes.",
            "T-1", _NULL_POLICY_MINP, rng,
        ))
    for w in STD_WINDOWS:
        rng = f"[T-{w}d, T-1] trailing over observed rows"
        specs.append(_g(
            f"roll_std_{w}d", "price_history", "numeric",
            f"Sample standard deviation of modal_price over {rng}; "
            "NULL when fewer than 2 observed rows.", "T-1", _NULL_POLICY_MINP, rng,
        ))
    for w in ROLL_WINDOWS:
        rng = f"[T-{w}d, T-1] trailing over observed rows"
        for kind in ("min", "max"):
            specs.append(_g(
                f"roll_{kind}_{w}d", "price_history", "numeric",
                f"{kind.capitalize()} modal_price over {rng}.", "T-1", _NULL_POLICY_MINP, rng,
            ))
    for w in ROLL_WINDOWS:
        rng = f"[T-{w}d, T-1] trailing over observed rows"
        specs.append(_g(
            f"obs_count_{w}d", "price_history", "integer",
            f"Number of observed rows in {rng}; lets models discount sparse windows.", "T-1", "always computed", rng,
        ))
    specs += [
        _g("price_change_pct_1d", "price_history", "numeric",
           "(price_lag_1d - price_lag_2d) / price_lag_2d: change between the last two observations.",
           "T-2"),
        _g("price_change_pct_7d", "price_history", "numeric",
           "(price_lag_1d - price_lag_7d) / price_lag_7d.", "T-7"),
        _g("price_change_pct_14d", "price_history", "numeric",
           "(price_lag_1d - price_lag_14d) / price_lag_14d.", "T-14"),
        _g("price_change_pct_30d", "price_history", "numeric",
           "(price_lag_1d - price_lag_30d) / price_lag_30d.", "T-30"),
        _g("momentum_7_30", "price_history", "numeric",
           "(roll_mean_7d - roll_mean_30d) / roll_mean_30d: short window vs long window.",
           "T-1"),
        _g("momentum_14_30", "price_history", "numeric",
           "(roll_mean_14d - roll_mean_30d) / roll_mean_30d: matches the 14-day "
           "forecast horizon.", "T-1"),
        _g("momentum_30_90", "price_history", "numeric",
           "(roll_mean_30d - roll_mean_90d) / roll_mean_90d.", "T-1"),
        _g("obs_density_30d", "price_history", "numeric",
           "obs_count_30d / 30: share of the trailing 30 days that actually reported; "
           "the primary sparse-series signal (e.g. Ragi).", "T-1",
           "always computed", "[T-30d, T-1] trailing over observed rows"),
        _g("volatility_cv_7d", "price_history", "numeric",
           "roll_std_7d / roll_mean_7d: coefficient of variation over 7 days.", "T-1"),
        _g("volatility_cv_30d", "price_history", "numeric",
           "roll_std_30d / roll_mean_30d: coefficient of variation over 30 days.", "T-1"),
        _g("spread_pct_last", "price_history", "numeric",
           "(last_known_price - roll_mean_7d) / roll_mean_7d: how far the latest observed "
           "price sits from its trailing 7-day mean.", "T-1"),
    ]
    return specs


def _state_pooled():
    specs = []
    for w, minp in STATE_ROLL_WINDOWS.items():
        rng = f"[T-{w}d, T-1] over all mandis of commodity+state"
        specs.append(_g(
            f"state_roll_mean_{w}d", "state_pooled", "numeric",
            f"Pooled mean modal_price over {rng}; serves the commodity+state "
            "minimum unit when a mandi is sparse.", "T-1", _NULL_POLICY_MINP, rng,
        ))
    rng7 = "[T-7d, T-1] over all mandis of commodity+state"
    rng30 = "[T-30d, T-1] over all mandis of commodity+state"
    specs += [
        _g("state_obs_count_7d", "state_pooled", "integer",
           f"Observed rows in {rng7}.", "T-1", "always computed", rng7),
        _g("state_mandis_reporting_7d", "state_pooled", "integer",
           f"Distinct mandis reporting in {rng7}.", "T-1", "always computed", rng7),
        _g("state_obs_count_30d", "state_pooled", "integer",
           f"Observed rows in {rng30}; the state-level density signal.", "T-1",
           "always computed", rng30),
    ]
    for w, b in STATE_BASE_WINDOWS.items():
        rng = f"[T-{w}d, T-1] vs [T-{b['lag_from']}d, T-{b['lag_to']}d]"
        specs.append(_g(
            f"state_ret_{w}d", "state_pooled", "numeric",
            f"(pooled state mean over [T-{w}d, T-1] - pooled state mean over "
            f"[T-{b['lag_from']}d, T-{b['lag_to']}d]) / the latter: the state-level "
            "return, available even when this mandi did not report.",
            "T-1", _NULL_POLICY_MINP, rng,
        ))
    return specs


def _seasonality():
    return [
        _g("dow", "seasonality", "smallint",
           "Day of week of T (PostgreSQL EXTRACT(dow), 0=Sunday).", _T, "always computed"),
        _g("dow_mon", "seasonality", "boolean",
           "TRUE when T is a Monday (day-of-week dummy; Sunday is the baseline).", _T, "always computed"),
        _g("dow_tue", "seasonality", "boolean",
           "TRUE when T is a Tuesday.", _T, "always computed"),
        _g("dow_wed", "seasonality", "boolean",
           "TRUE when T is a Wednesday.", _T, "always computed"),
        _g("dow_thu", "seasonality", "boolean",
           "TRUE when T is a Thursday.", _T, "always computed"),
        _g("dow_fri", "seasonality", "boolean",
           "TRUE when T is a Friday.", _T, "always computed"),
        _g("dow_sat", "seasonality", "boolean",
           "TRUE when T is a Saturday.", _T, "always computed"),
        _g("is_weekend", "seasonality", "boolean",
           "TRUE when T is Saturday or Sunday.", _T, "always computed"),
        _g("dom", "seasonality", "smallint", "Day of month of T.", _T, "always computed"),
        _g("doy", "seasonality", "smallint", "Day of year of T.", _T, "always computed"),
        _g("woy", "seasonality", "smallint", "ISO week of year of T.", _T, "always computed"),
        _g("month", "seasonality", "smallint", "Month of T (1-12).", _T, "always computed"),
        _g("quarter", "seasonality", "smallint", "Quarter of T (1-4).", _T, "always computed"),
        _g("days_to_month_end", "seasonality", "smallint",
           "Days from T to the last day of T's calendar month (0 on the last day).",
           _T, "always computed"),
        _g("gap_age_days", "seasonality", "integer",
           "Days since the end of the series' most recent gap in "
           "market_intel.calendar_gaps whose gap_end < T (same commodity and mandi; "
           "gap series matched on normalized state/district/market/commodity names).",
           "T-1", "NULL when the gap ledger holds no gap for the series ending before T"),
        _g("fin_year", "seasonality", "smallint",
           "Indian financial year of T (starts April): FY start calendar year.", _T, "always computed"),
        _g("fin_month", "seasonality", "smallint",
           "Month within the Indian financial year (April=1, March=12).", _T, "always computed"),
        _g("fourier_sin_1", "seasonality", "double precision",
           f"sin(2*pi*doy/{FOURIER_PERIOD_DAYS}): annual first harmonic.", _T, "always computed"),
        _g("fourier_cos_1", "seasonality", "double precision",
           f"cos(2*pi*doy/{FOURIER_PERIOD_DAYS}).", _T, "always computed"),
        _g("fourier_sin_2", "seasonality", "double precision",
           f"sin(4*pi*doy/{FOURIER_PERIOD_DAYS}): annual second harmonic.", _T, "always computed"),
        _g("fourier_cos_2", "seasonality", "double precision",
           f"cos(4*pi*doy/{FOURIER_PERIOD_DAYS}).", _T, "always computed"),
        _g("is_sowing_season", "seasonality", "boolean",
           "T's month is in sowing_months of the commodity's crop_calendar row "
           "(state-specific row preferred, national default otherwise).", _T,
           "false when no crop_calendar row covers the commodity"),
        _g("is_harvest_season", "seasonality", "boolean",
           "T's month is in harvest_months of the crop_calendar row.", _T,
           "false when no crop_calendar row covers the commodity"),
        _g("is_marketing_window", "seasonality", "boolean",
           "T's month is in marketing_months of the crop_calendar row.", _T,
           "false when no crop_calendar row covers the commodity"),
        _g("is_peak_window", "seasonality", "boolean",
           "T's month is in peak_months (the seeded peak supply/arrival window) "
           "of the crop_calendar row.", _T,
           "false when no crop_calendar row covers the commodity"),
        _g("crop_calendar_known", "seasonality", "boolean",
           "Whether any crop_calendar row covers this commodity (state rows count).", _T,
           "always computed"),
        _g("days_to_next_festival", "seasonality", "integer",
           f"fest_date - T of the next seeded festival within {FESTIVAL_LOOKAHEAD_DAYS} days "
           "(national or this state); NULL when none.", _T,
           f"NULL when no festival within {FESTIVAL_LOOKAHEAD_DAYS} days"),
        _g("days_since_prev_festival", "seasonality", "integer",
           f"T - fest_date of the previous seeded festival within {FESTIVAL_LOOKAHEAD_DAYS} days; "
           "NULL when none.", _T,
           f"NULL when no festival within {FESTIVAL_LOOKAHEAD_DAYS} days"),
        _g("is_national_festival_3d", "seasonality", "boolean",
           f"A national festival falls within +/-{FESTIVAL_FLAG_DAYS} days of T.", _T, "always computed"),
        _g("is_state_festival_3d", "seasonality", "boolean",
           f"A state-specific festival of this state falls within +/-{FESTIVAL_FLAG_DAYS} days of T.",
           _T, "always computed"),
        _g("festival_lead_7d", "seasonality", "boolean",
           f"A national or this state's festival falls in [T, T+{FESTIVAL_EDGE_DAYS}]: "
           "the pre-festival demand run-up window.", _T, "always computed"),
        _g("festival_lag_7d", "seasonality", "boolean",
           f"A national or this state's festival falls in [T-{FESTIVAL_EDGE_DAYS}, T]: "
           "the post-festival window.", _T, "always computed"),
    ]


def _arrivals():
    return [
        _g("arrivals_last", "arrivals", "numeric",
           "Reported arrivals quantity at T-1 "
           "(daily_mandi_price_aggregates.arrival_quantity).", "T-1",
           "NULL when no arrivals observed at T-1 (this feed carries none)"),
        _g("arrivals_avg_7d", "arrivals", "numeric",
           "Mean arrivals over [T-7d, T-1] trailing over observed rows.", "T-1",
           "NULL when observed arrivals in window < 3; otherwise computed from observed rows only"),
        _g("arrivals_avg_30d", "arrivals", "numeric",
           "Mean arrivals over [T-30d, T-1] trailing over observed rows.", "T-1",
           "NULL when observed arrivals in window < 10; otherwise computed from observed rows only"),
        _g("arrivals_pct_change_7d", "arrivals", "numeric",
           "(mean arrivals [T-7d, T-1] - mean arrivals [T-14d, T-8d]) / "
           "mean arrivals [T-14d, T-8d].", "T-14",
           "NULL when either 7-day arrivals average is missing"),
        _g("arrivals_vol_30d", "arrivals", "numeric",
           "Sample standard deviation of arrivals over [T-30d, T-1]; "
           "NULL when fewer than 2 observed arrivals.", "T-1",
           "NULL when observed arrivals in window < 2"),
        _g("arrivals_missing_7d", "arrivals", "boolean",
           "TRUE when zero observed arrivals rows fall in [T-7d, T-1] "
           "(also TRUE while the feed carries no arrivals at all): missingness "
           "is explicit, never fabricated.", "T-1", "always computed"),
        _g("arrivals_present", "arrivals", "boolean",
           "TRUE when an arrival quantity was observed at T-1 (the same "
           "observation as arrivals_last); FALSE means missing, never zero.",
           "T-1", "always computed"),
    ]


def _weather():
    return [
        _g("rain_7d_mm", "weather", "double precision",
           "Cumulative rainfall over [T-7d, T-1] from features.weather_daily "
           "(district row when present, else the state row).", "T-1",
           "NULL when no weather observation falls in the window; never filled"),
        _g("rain_30d_mm", "weather", "double precision",
           "Cumulative rainfall over [T-30d, T-1] from features.weather_daily "
           "(district row when present, else the state row).", "T-1",
           "NULL when no weather observation falls in the window; never filled"),
        _g("tmax_c", "weather", "double precision",
           "Latest daily max temperature at obs_date <= T-1 from "
           "features.weather_daily (district row when present, else state).", "T-1",
           "NULL when no weather observation exists at or before T-1; never filled"),
        _g("tmin_c", "weather", "double precision",
           "Latest daily min temperature at obs_date <= T-1 from "
           "features.weather_daily (district row when present, else state).", "T-1",
           "NULL when no weather observation exists at or before T-1; never filled"),
        _g("rain_cum_year_mm", "weather", "double precision",
           "Calendar-year-to-date cumulative rainfall from features.v_weather_seasonal "
           "at the latest obs_date <= T-1.", "T-1",
           "NULL when no weather observation exists at or before T-1; never filled"),
        _g("rain_cum_monsoon_mm", "weather", "double precision",
           "Monsoon-season-to-date (Jun-Sep) cumulative rainfall from "
           "features.v_weather_seasonal at the latest obs_date <= T-1.", "T-1",
           "NULL when no weather observation exists at or before T-1; never filled"),
        _g("rain_cum_anomaly_pct", "weather", "double precision",
           "(season-to-date monsoon cumulative rainfall at obs_date <= T-1 / mean "
           "of the same month-day cumulative over strictly prior years - 1) * 100.", "T-1",
           "NULL when no prior year covers the same month-day or the current year "
           "has no observation at or before T-1"),
        _g("temp_cum_anomaly_c", "weather", "double precision",
           "(mean temp_max_c from monsoon onset to obs_date <= T-1 - mean over the "
           "same window in strictly prior years), in degrees C.", "T-1",
           "NULL when no prior year covers the same window or the current year "
           "has no observation at or before T-1"),
        _g("rh_mean_pct", "weather", "double precision", "Mean relative humidity. Dormant.", "T-1",
           "NULL until a weather source is connected"),
        _g("rain_growing_mm", "weather", "double precision",
           "Cumulative rainfall over the commodity's sowing-to-harvest window "
           "ending at T-1. Dormant with the weather source.", "T-1",
           "NULL until a weather source is connected"),
        _g("rain_harvest_mm", "weather", "double precision",
           "Cumulative rainfall over the harvest/marketing window ending at T-1. "
           "Dormant with the weather source.", "T-1",
           "NULL until a weather source is connected"),
        _g("extreme_rain_flag", "weather", "boolean",
           "Extreme rainfall event near T. NULL (not false) while dormant: unknown, "
           "not known-clear.", "T-1",
           "NULL until a weather source is connected"),
        _g("extreme_heat_flag", "weather", "boolean",
           "Extreme heat event near T. NULL while dormant.", "T-1",
           "NULL until a weather source is connected"),
    ]


def _futures():
    return [
        _g("futures_present", "futures", "boolean",
           "True iff the row's commodity has a mapped futures series in "
           "features.futures_daily with a trade_date <= T-1.", "T-1",
           "always computed; false when unmapped or no trade_date <= T-1"),
        _g("futures_last_price", "futures", "numeric",
           "Nearest-expiry contract price on the latest trade_date <= T-1 "
           "(features.futures_daily via features.futures_commodity_map).", "T-1",
           "NULL when no mapped futures trade_date exists at or before T-1; "
           "never substituted from another commodity"),
        _g("futures_days_to_expiry", "futures", "integer",
           "Days to expiry of the nearest-expiry contract priced by "
           "futures_last_price.", "T-1",
           "NULL when futures_last_price is NULL"),
        _g("futures_basis_pct", "futures", "double precision",
           "(futures_last_price / last_known_price - 1) * 100 when both exist.", "T-1",
           "NULL when futures_last_price or last_known_price is NULL"),
        _g("futures_curve_slope_pct", "futures", "double precision",
           "(far contract - near contract) / near contract * 100 on the latest "
           "trade_date <= T-1, far/near being the furthest/nearest expiry of that "
           "trade_date.", "T-1",
           "NULL when fewer than two contracts trade on that trade_date or the "
           "near price is zero"),
    ]


def _location():
    return [
        _g("region_cluster", "location", "smallint",
           "Deterministic regional cluster: 2-degree lat/lon grid cell of the "
           "mandi's mandi_master geometry, floor(lat/2)*100 + floor(lon/2). "
           "Geometry is published-in-advance data (no price information).", _T,
           "NULL when the mandi has no geometry in mandi_master"),
        _g("nbr_price_mean_7d", "location", "numeric",
           f"Neighbour-pooled mean modal_price over [T-7d, T-1] across the "
           f"{NEIGHBOUR_K} nearest mandis within {NEIGHBOUR_MAX_KM} km (same commodity, any state).",
           "T-1", "NULL when the mandi has no neighbour row (no geometry) or too few observations"),
        _g("nbr_price_mean_30d", "location", "numeric",
           f"Neighbour-pooled mean modal_price over [T-30d, T-1].", "T-1",
           "NULL when the mandi has no neighbour row (no geometry) or too few observations"),
        _g("nbr_obs_count_7d", "location", "integer",
           f"Observed neighbour rows in [T-7d, T-1].", "T-1",
           "NULL when the mandi has no neighbour row (no geometry)"),
    ]


def _market_structure():
    return [
        _g("variety_last", "market_structure", "text",
           "Variety on the most recent observation at or before T-1.", "T-1",
           "NULL when no prior observation or the source left variety empty"),
        _g("grade_last", "market_structure", "text",
           "Grade on the most recent observation at or before T-1.", "T-1",
           "NULL when no prior observation or the source left grade empty"),
        _g("completeness_90d", "market_structure", "double precision",
           "obs_count_90d / 90: reporting completeness of the last 90 days.", "T-1",
           "NULL when obs_count_90d is NULL"),
        _g("freshness_days", "market_structure", "integer",
           "T minus the latest source ingestion date (ingested_at) among observations "
           "at or before T-1: how fresh the underlying pipeline data was at issue time. "
           "Negative = the row was backfilled after the issue date (common in this feed).",
           "T-1", "NULL when no prior observation"),
        _g("mandi_type", "market_structure", "text",
           "Reserved for a market-type source (APMC/terminal/Uzhavar Sandhai...). Dormant.",
           "T-1", "NULL until a source is connected"),
    ]


def _policy():
    return [
        _g("msp_floor_inr_qtl", "policy", "numeric",
           "Minimum support price (INR/quintal) of the market_intel.msp_series "
           "row whose commodity name matches the row's commodity (case-insensitive) "
           "and whose effective_from..effective_to covers T.", _T,
           "NULL when no MSP series matches the commodity or covers T; never substituted"),
        _g("price_to_msp_ratio", "policy", "numeric",
           "last_known_price (T-1) / msp_floor_inr_qtl.", "T-1",
           "NULL when last_known_price or the covering MSP floor is NULL"),
    ]


FEATURE_SPECS = _price_history() + _state_pooled() + _seasonality() + _arrivals() \
    + _weather() + _futures() + _location() + _market_structure() + _policy()

FEATURE_GROUPS = ("price_history", "state_pooled", "seasonality", "arrivals",
                  "weather", "futures", "location", "market_structure", "policy")

# Key columns are part of the table but not features.
KEY_COLUMNS = ("commodity_id", "state_id", "district_id", "mandi_id", "price_date",
               "feature_version", "generated_at")


def feature_columns():
    """Feature column names in DDL order (excludes key columns)."""
    return tuple(s["name"] for s in FEATURE_SPECS)


def validate_specs():
    """Raise if the spec itself is inconsistent (called by build and tests)."""
    names = [s["name"] for s in FEATURE_SPECS]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ValueError(f"duplicate feature names in FEATURE_SPECS: {sorted(dupes)}")
    bad_group = [s["name"] for s in FEATURE_SPECS if s["group"] not in FEATURE_GROUPS]
    if bad_group:
        raise ValueError(f"features with unknown group: {bad_group}")
    known_windows = set(ROLL_WINDOWS) | set(STATE_ROLL_WINDOWS)
    for s in FEATURE_SPECS:
        if s["window"] is not None and not any(str(w) in s["window"] for w in known_windows):
            raise ValueError(f"{s['name']}: window {s['window']!r} not among declared windows")
    return len(names)


def temporal_split(min_date, max_date, train_end=None, val_end=None,
                   val_frac=0.15, test_frac=0.15):
    """Strictly ordered, shuffle-free split of an observed date span.

    Rows are assigned by price_date only: train < validation < test.
    Either pass explicit cutoffs (train_end, val_end) or fractions of the
    span. Returns a dict of date boundaries; rows on dates after test_end
    remain unassigned (holdout of the most recent data).

    The caller is responsible for only feeding observed dates — rows on
    unobserved dates are never generated by the builder.
    """
    import datetime as _dt

    def _d(x):
        if isinstance(x, _dt.date):
            return x
        return _dt.date.fromisoformat(str(x))

    lo, hi = _d(min_date), _d(max_date)
    if hi < lo:
        raise ValueError(f"max_date {hi} before min_date {lo}")
    span = (hi - lo).days
    if train_end is None and val_end is None:
        if val_frac <= 0 or test_frac <= 0 or val_frac + test_frac >= 1:
            raise ValueError("val_frac and test_frac must be positive and sum < 1")
        train_end = lo + _dt.timedelta(days=round(span * (1 - val_frac - test_frac)))
        val_end = train_end + _dt.timedelta(days=round(span * val_frac))
    if train_end is None or val_end is None:
        raise ValueError("pass both train_end and val_end, or neither")
    train_end, val_end = _d(train_end), _d(val_end)
    if not (lo <= train_end < val_end <= hi):
        raise ValueError(
            f"split must satisfy min_date <= train_end < val_end <= max_date; "
            f"got {lo} <= {train_end} < {val_end} <= {hi}")
    return {
        "train_start": lo,
        "train_end": train_end,
        "val_start": train_end + _dt.timedelta(days=1),
        "val_end": val_end,
        "test_start": val_end + _dt.timedelta(days=1),
        "test_end": hi,
    }
