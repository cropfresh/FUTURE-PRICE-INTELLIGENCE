"""Horizon policy (epic-horizon-policy, story 4.1; REQ-27, REQ-28).

Decides whether an advisory horizon request is served, refused with a named
reason, or invalid. The supported horizons are the seven the engine serves
(`forecasting.horizons.SUPPORTED_HORIZONS`); the platform cap is 180 days.
Crop-class ceilings come from `market_intel.commodity_entity` (migration
024) and a commodity whose measured historical forecast error exceeds the
perishable ceiling (25% MAPE — the OQ-2 placeholder, horizon-policy §2) is
refused beyond 30 days. An unresolved commodity classifies as `other` /
`perishable` / 30 days: fail closed, never open.

Read-only: pure functions of (commodity, horizon, DB rows). `measured_error`
reads the evaluated live forecast MAPE per commodity
(`backtests.v_forecast_accuracy_by_commodity`); a commodity with no
evaluated forecasts has no error evidence, so no error-based refusal — the
class ceiling still applies.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.forecasting import horizons

MAX_HORIZON_DAYS = 180
SUPPORTED_HORIZONS = horizons.SUPPORTED_HORIZONS
PERISHABLE_CEILING_DAYS = 30
PERISHABLE_ERROR_CEILING_PCT = 25.0

STATUS_SUPPORTED = "supported"
STATUS_REFUSED = "unsupported_horizon_for_crop"
STATUS_INVALID = "invalid_horizon"

_FALLBACK = ("other", "perishable", PERISHABLE_CEILING_DAYS)


@dataclass(frozen=True)
class PolicyDecision:
    status: str  # supported | unsupported_horizon_for_crop | invalid_horizon
    horizon_days: int
    reason: str | None = None
    max_supported_horizon_days: int | None = None
    crop_class: str | None = None
    ceiling: str | None = None
    measured_error_pct: float | None = None

    @property
    def supported(self) -> bool:
        return self.status == STATUS_SUPPORTED

    @property
    def invalid(self) -> bool:
        return self.status == STATUS_INVALID

    @property
    def refused(self) -> bool:
        return self.status == STATUS_REFUSED


def classify(conn, commodity: str) -> tuple[str, str, int]:
    """(crop_class, storability, max_horizon_days) for a commodity."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT group_name, storability, max_horizon_days
               FROM market_intel.commodity_entity
               WHERE commodity_name = %s""",
            (commodity,),
        )
        row = cur.fetchone()
    if row is None or row[2] is None:
        return _FALLBACK
    return (row[0] or _FALLBACK[0], row[1] or _FALLBACK[1], int(row[2]))


def measured_error(conn, commodity: str) -> float | None:
    """Measured historical forecast error (MAPE %), or None without evidence."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT mape FROM backtests.v_forecast_accuracy_by_commodity
               WHERE commodity = %s""",
            (commodity,),
        )
        row = cur.fetchone()
    if row is None or row[0] is None:
        return None
    return float(row[0]) * 100.0


def evaluate(conn, commodity: str, horizon: int) -> PolicyDecision:
    """Order: cap > supported set > error ceiling > class ceiling (§2)."""
    supported_text = ", ".join(str(h) for h in SUPPORTED_HORIZONS)
    if horizon > MAX_HORIZON_DAYS:
        return PolicyDecision(
            status=STATUS_INVALID,
            horizon_days=horizon,
            reason=(
                f"INVALID_HORIZON: a {horizon}-day horizon exceeds the "
                f"{MAX_HORIZON_DAYS}-day advisory cap; supported horizons: "
                f"{supported_text}"
            ),
        )
    if horizon not in SUPPORTED_HORIZONS:
        return PolicyDecision(
            status=STATUS_INVALID,
            horizon_days=horizon,
            reason=(
                f"INVALID_HORIZON: the supported horizons are "
                f"{supported_text}; {horizon} days is not served"
            ),
        )
    crop_class, storability, class_max = classify(conn, commodity)
    err = measured_error(conn, commodity)
    err_pct = None if err is None else round(err, 2)
    error_exceeded = err is not None and err > PERISHABLE_ERROR_CEILING_PCT
    effective_max = min(
        class_max,
        PERISHABLE_CEILING_DAYS if error_exceeded else MAX_HORIZON_DAYS,
    )
    if error_exceeded and horizon > PERISHABLE_CEILING_DAYS:
        return PolicyDecision(
            status=STATUS_REFUSED,
            horizon_days=horizon,
            reason=(
                f"historical forecast error {err:.2f}% exceeds the "
                f"{PERISHABLE_ERROR_CEILING_PCT:g}% MAPE ceiling; {commodity} "
                f"({crop_class}) is refused beyond "
                f"{effective_max} days"
            ),
            max_supported_horizon_days=effective_max,
            crop_class=crop_class,
            ceiling=f"{PERISHABLE_ERROR_CEILING_PCT:g}% MAPE error ceiling",
            measured_error_pct=err_pct,
        )
    if horizon > class_max:
        return PolicyDecision(
            status=STATUS_REFUSED,
            horizon_days=horizon,
            reason=(
                f"{commodity} is crop class '{crop_class}' ({storability}) "
                f"with a {class_max}-day ceiling; {horizon} days exceeds it"
            ),
            max_supported_horizon_days=class_max,
            crop_class=crop_class,
            ceiling=f"{class_max}-day crop-class ceiling",
            measured_error_pct=err_pct,
        )
    return PolicyDecision(
        status=STATUS_SUPPORTED,
        horizon_days=horizon,
        max_supported_horizon_days=effective_max,
        crop_class=crop_class,
        measured_error_pct=err_pct,
    )


def refusal_body(decision: PolicyDecision, commodity: str) -> dict:
    """200 refusal payload: status named, forecast always null."""
    return {
        "commodity": commodity,
        "days": decision.horizon_days,
        "status": decision.status,
        "crop_class": decision.crop_class,
        "max_supported_horizon_days": decision.max_supported_horizon_days,
        "ceiling": decision.ceiling,
        "measured_error_pct": decision.measured_error_pct,
        "reason": decision.reason,
        "forecast": None,
    }
