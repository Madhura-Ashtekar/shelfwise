"""Unit tests for the planning maths (no database)."""

from datetime import date, timedelta

import pytest

from app.planning import (
    REVIEW_PERIOD_DAYS,
    PlanningInput,
    Status,
    effective_lead_time,
    forecast,
    plan,
    round_up,
    trend_ratio,
    weekday_profile,
)

AS_OF = date(2026, 6, 1)  # a Monday


def flat(units: float, days: int = 120) -> list[float]:
    return [units] * days


def test_constant_demand_gives_simple_reorder_point():
    r = plan(PlanningInput(history=flat(10), as_of=AS_OF, on_hand=1000, on_order=0, lead_time_days=20))
    assert r.avg_daily_demand == pytest.approx(10)
    assert r.demand_std == 0
    assert r.safety_stock == 0  # no variability -> no safety stock needed
    assert REVIEW_PERIOD_DAYS == 7
    assert r.reorder_point == 270  # 10/day * (20-day lead time + 7 days until the next weekly review)
    assert r.days_of_cover == 100
    assert r.status == Status.HEALTHY
    assert r.recommended_qty == 0


def test_safety_stock_grows_with_variability_and_lead_time():
    noisy = [5, 15] * 60
    short = plan(PlanningInput(history=noisy, as_of=AS_OF, on_hand=500, on_order=0, lead_time_days=9))
    long = plan(PlanningInput(history=noisy, as_of=AS_OF, on_hand=500, on_order=0, lead_time_days=36))
    assert short.safety_stock > 0
    # Covers the lead time plus the 7-day review period: sqrt((36 + 7) / (9 + 7))
    assert long.safety_stock == pytest.approx(short.safety_stock * ((36 + 7) / (9 + 7)) ** 0.5, abs=1)


def test_unreliable_supplier_needs_more_safety_stock():
    noisy = [5, 15] * 60
    reliable = plan(PlanningInput(history=noisy, as_of=AS_OF, on_hand=500, on_order=0, lead_time_days=20))
    erratic = plan(
        PlanningInput(history=noisy, as_of=AS_OF, on_hand=500, on_order=0, lead_time_days=20, lead_time_std_days=5)
    )
    # z * sqrt(27 * 5^2 + (10 * 5)^2) = 1.645 * sqrt(675 + 2500)
    assert erratic.safety_stock == round(1.645 * (27 * 25 + 2500) ** 0.5)
    assert erratic.safety_stock > reliable.safety_stock


def test_lead_time_is_learned_from_deliveries():
    assert effective_lead_time(28, [30, 35]) == (28, 0.0)  # too few deliveries: trust the quote
    lead, std = effective_lead_time(28, [28, 30, 41])  # usually late
    assert lead == 33 and std == pytest.approx(5.72, abs=0.01)
    assert effective_lead_time(28, [20, 21, 22])[0] == 28  # early deliveries never shorten the plan


def test_critical_when_stock_cannot_last_the_lead_time():
    r = plan(PlanningInput(history=flat(10), as_of=AS_OF, on_hand=100, on_order=0, lead_time_days=30))
    assert r.status == Status.CRITICAL
    assert r.stockout_date == AS_OF + timedelta(days=10)


def test_stock_on_order_counts_towards_position():
    r = plan(PlanningInput(history=flat(10), as_of=AS_OF, on_hand=100, on_order=400, lead_time_days=30))
    assert r.inventory_position == 500
    assert r.status == Status.HEALTHY


def test_recommendation_rounds_to_case_pack_and_respects_moq():
    r = plan(
        PlanningInput(history=flat(10), as_of=AS_OF, on_hand=250, on_order=0, lead_time_days=30, case_pack=12, moq=48)
    )
    # 250 on hand < 300 needed over the lead time -> critical.
    # order up to (30 lead + 7 review + 21 cover days) * 10 = 580; 580 - 250 = 330 -> case pack: 336
    assert r.status == Status.CRITICAL
    assert r.recommended_qty == 336
    small = plan(
        PlanningInput(history=flat(1), as_of=AS_OF, on_hand=25, on_order=0, lead_time_days=30, case_pack=12, moq=240)
    )
    assert small.recommended_qty == 240


def test_overstock_and_no_demand():
    assert (
        plan(PlanningInput(history=flat(1), as_of=AS_OF, on_hand=1000, on_order=0, lead_time_days=10)).status
        == Status.OVERSTOCK
    )
    dead = plan(PlanningInput(history=flat(0), as_of=AS_OF, on_hand=50, on_order=0, lead_time_days=10))
    assert dead.status == Status.OVERSTOCK
    assert dead.days_of_cover is None


def test_weekday_profile_detects_weekend_peaks():
    # Monday-first history: weekends sell double.
    history = [20.0 if (AS_OF - timedelta(days=56 - i)).weekday() >= 5 else 10.0 for i in range(56)]
    profile = weekday_profile(history, AS_OF)
    assert profile[5] == pytest.approx(2 * profile[0])
    assert sum(profile) / 7 == pytest.approx(1.0)


def test_trend_is_damped_and_clamped():
    assert trend_ratio([10] * 14 + [20] * 14) == 1.5  # +100% clamped to +50%
    fc = forecast([10] * 14 + [12] * 14, AS_OF, horizon=7)
    # base = 11, trend 1.2 -> half applied -> 11 * 1.1
    assert sum(u for _, u in fc) / 7 == pytest.approx(12.1)


def test_round_up():
    assert round_up(0, 12) == 0
    assert round_up(1, 12) == 12
    assert round_up(24, 12) == 24
