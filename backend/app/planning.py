"""Inventory planning maths. Pure functions, no I/O, so they are easy to unit test.

The approach is deliberately classic and explainable (what a planner would do in a
spreadsheet), not machine learning:

1. Forecast: 28-day average demand, adjusted by a damped trend (last 14 vs prior 14 days)
   and a day-of-week seasonality profile from the last 8 weeks.
2. Safety stock for a 95% cycle service level, covering both demand swings and late deliveries:
   z * sqrt((L + R) * sigma_daily^2 + avg_daily^2 * sigma_lead_time^2).
3. Reorder point (periodic review): forecast demand over lead time L + review period R, plus
   safety stock. Orders are reviewed weekly, so stock must last until the next review's order
   arrives, not just one lead time.
4. Order quantity (order-up-to): demand over L + R + ORDER_COVER_DAYS + safety stock, minus the
   inventory position, rounded up to the case pack and at least the MOQ.

The review period and the lead-time term came out of the backtest (app/backtest.py): planning
for one lead time only lost ~11% of sales when orders were reviewed weekly.

The LLM agent never does this arithmetic; it reads the results and decides/explains.
"""

import math
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum

SERVICE_LEVEL_Z = 1.645  # 95% cycle service level
REVIEW_PERIOD_DAYS = 7  # the planning review runs weekly
ORDER_COVER_DAYS = 21  # each order adds about three weeks of stock beyond the next review
OVERSTOCK_DAYS = 150  # more on-hand cover than this ties up cash
FORECAST_HORIZON_DAYS = 180


class Status(StrEnum):
    CRITICAL = "critical"  # will run out before a new order can arrive
    REORDER = "reorder"  # below the reorder point: order now
    HEALTHY = "healthy"
    OVERSTOCK = "overstock"


@dataclass(frozen=True)
class PlanningInput:
    history: list[float]  # daily units (all channels), oldest first, ending yesterday
    as_of: date  # first forecast day (today)
    on_hand: int
    on_order: int
    lead_time_days: int
    case_pack: int = 1
    moq: int = 1
    lead_time_std_days: float = 0.0  # spread of the supplier's actual delivery times, if known


@dataclass
class PlanningResult:
    avg_daily_demand: float
    trend_pct: float
    demand_std: float
    safety_stock: int
    lead_time_demand: int
    reorder_point: int
    inventory_position: int
    days_of_cover: int | None  # days until on-hand runs out; None = beyond the horizon
    stockout_date: date | None
    status: Status
    recommended_qty: int
    forecast: list[tuple[date, float]] = field(repr=False)


def weekday_profile(history: list[float], as_of: date, weeks: int = 8) -> list[float]:
    """Relative demand per weekday (Mon=0), averaging 1.0. Flat if there is too little data."""
    window = history[-weeks * 7 :]
    if len(window) < 14 or sum(window) == 0:
        return [1.0] * 7
    start = as_of - timedelta(days=len(window))
    buckets: list[list[float]] = [[] for _ in range(7)]
    for i, units in enumerate(window):
        buckets[(start + timedelta(days=i)).weekday()].append(units)
    overall = statistics.fmean(window)
    profile = [statistics.fmean(b) / overall if b else 1.0 for b in buckets]
    mean = statistics.fmean(profile)
    return [p / mean for p in profile]


def trend_ratio(history: list[float]) -> float:
    """Last 14 days vs the 14 before, clamped so one promo week cannot explode the forecast."""
    if len(history) < 28:
        return 1.0
    recent = statistics.fmean(history[-14:])
    prior = statistics.fmean(history[-28:-14])
    if prior == 0:
        return 1.0 if recent == 0 else 1.5
    return max(0.7, min(1.5, recent / prior))


def forecast(
    history: list[float],
    as_of: date,
    horizon: int = FORECAST_HORIZON_DAYS,
    *,
    use_trend: bool = True,
    use_weekday: bool = True,
) -> list[tuple[date, float]]:
    """use_trend / use_weekday exist so the backtest can measure what each adjustment is worth."""
    if not history:
        return [(as_of + timedelta(days=i), 0.0) for i in range(horizon)]
    base = statistics.fmean(history[-28:])
    trend = trend_ratio(history) if use_trend else 1.0
    damped = base * (1 + 0.5 * (trend - 1))  # apply half the recent momentum
    profile = weekday_profile(history, as_of) if use_weekday else [1.0] * 7
    return [(d, damped * profile[d.weekday()]) for d in (as_of + timedelta(days=i) for i in range(horizon))]


MIN_DELIVERIES = 3  # deliveries needed before observed lead times override the quoted one


def effective_lead_time(quoted_days: int, observed_days: list[float]) -> tuple[int, float]:
    """(lead time to plan with, its standard deviation) from the supplier's actual deliveries.

    Plans with the quoted lead time until there are a few deliveries, then with the observed
    average if that is longer (a supplier that is usually late), and adds the observed spread
    to safety stock.
    """
    if len(observed_days) < MIN_DELIVERIES:
        return quoted_days, 0.0
    mean = statistics.fmean(observed_days)
    return max(quoted_days, math.ceil(mean)), statistics.pstdev(observed_days)


def round_up(qty: float, multiple: int) -> int:
    return int(math.ceil(qty / multiple) * multiple) if qty > 0 else 0


def plan(inp: PlanningInput, *, use_trend: bool = True, use_weekday: bool = True) -> PlanningResult:
    fc = forecast(inp.history, inp.as_of, use_trend=use_trend, use_weekday=use_weekday)
    daily = [u for _, u in fc]
    recent = inp.history[-28:]
    avg = statistics.fmean(daily[:28]) if daily else 0.0
    sigma = statistics.pstdev(recent) if len(recent) >= 2 else 0.0

    lead = inp.lead_time_days
    protected = lead + REVIEW_PERIOD_DAYS  # stock must last until an order placed next review arrives
    safety_stock = round(SERVICE_LEVEL_Z * math.sqrt(protected * sigma**2 + (avg * inp.lead_time_std_days) ** 2))
    lead_time_demand = round(sum(daily[:lead]))
    reorder_point = round(sum(daily[:protected])) + safety_stock
    position = inp.on_hand + inp.on_order

    # Walk the forecast forward to find when on-hand stock runs out.
    days_of_cover: int | None = None
    remaining = float(inp.on_hand)
    for i, units in enumerate(daily):
        remaining -= units
        if remaining < 0:
            days_of_cover = i
            break
    stockout_date = inp.as_of + timedelta(days=days_of_cover) if days_of_cover is not None else None

    if avg <= 0:
        status = Status.OVERSTOCK if inp.on_hand > 0 else Status.HEALTHY
    elif position < lead_time_demand:
        status = Status.CRITICAL
    elif position < reorder_point:
        status = Status.REORDER
    elif days_of_cover is None or days_of_cover > OVERSTOCK_DAYS:
        status = Status.OVERSTOCK
    else:
        status = Status.HEALTHY

    recommended = 0
    if status in (Status.CRITICAL, Status.REORDER):
        order_up_to = sum(daily[: protected + ORDER_COVER_DAYS]) + safety_stock
        recommended = max(round_up(order_up_to - position, inp.case_pack), inp.moq)

    return PlanningResult(
        avg_daily_demand=round(avg, 2),
        trend_pct=round((trend_ratio(inp.history) - 1) * 100, 1),
        demand_std=round(sigma, 2),
        safety_stock=safety_stock,
        lead_time_demand=lead_time_demand,
        reorder_point=reorder_point,
        inventory_position=position,
        days_of_cover=days_of_cover,
        stockout_date=stockout_date,
        status=status,
        recommended_qty=recommended,
        forecast=fc,
    )
