"""The backtest's claims, kept true by CI: a year of simulated demand per scenario (no database)."""

import pytest

from app import backtest
from app.backtest import SCENARIOS, Outcome, engine, engine_v1, simulate

SEEDS = 8
BY_NAME = {s.name: s for s in SCENARIOS}


def outcome(scenario: str, make_policy) -> Outcome:
    runs = [simulate(BY_NAME[scenario], make_policy, seed) for seed in range(SEEDS)]
    return Outcome(
        demand=sum(o.demand for o in runs),
        sold=sum(o.sold for o in runs),
        stockout_days=sum(o.stockout_days for o in runs) // SEEDS,
        avg_on_hand=sum(o.avg_on_hand for o in runs) / SEEDS,
        orders=sum(o.orders for o in runs) // SEEDS,
    )


def lost(o: Outcome) -> float:
    return 1 - o.fill_rate


def test_simulation_is_deterministic_and_conserves_units():
    a = simulate(BY_NAME["steady"], engine(), seed=3)
    assert a == simulate(BY_NAME["steady"], engine(), seed=3)
    assert 0 < a.sold <= a.demand


def never_order():
    return lambda state: 0


def test_a_policy_that_never_orders_runs_out():
    assert outcome("steady", never_order).fill_rate < 0.1


@pytest.mark.parametrize("scenario", [s.name for s in SCENARIOS])
def test_engine_loses_far_fewer_sales_than_before_the_backtest(scenario):
    assert lost(outcome(scenario, engine())) < lost(outcome(scenario, engine_v1)) / 3


@pytest.mark.parametrize("scenario", ["steady", "declining"])
def test_engine_keeps_steady_and_fading_products_in_stock(scenario):
    assert lost(outcome(scenario, engine())) < 0.01


@pytest.mark.parametrize("scenario", ["steady", "declining", "jump"])
def test_engine_holds_less_stock_than_a_weekly_days_of_cover_rule(scenario):
    ours, rule = outcome(scenario, engine()), outcome(scenario, backtest.days_of_cover_rule)
    assert ours.avg_on_hand < 0.85 * rule.avg_on_hand
    assert lost(ours) < lost(rule) + 0.015


def test_learning_supplier_delays_from_deliveries_cuts_lost_sales():
    learned = outcome("late_supplier", engine())
    quoted_only = outcome("late_supplier", engine(learn_lead_time=False))
    assert lost(learned) < 0.6 * lost(quoted_only)


def test_trend_and_weekday_adjustments_help_with_seasonal_demand():
    assert lost(outcome("seasonal", engine())) < lost(outcome("seasonal", engine(use_trend=False, use_weekday=False)))


def test_markdown_table_has_a_row_per_scenario_and_policy():
    table = backtest.markdown(backtest.run(seeds=1, scenarios=SCENARIOS[:1]))
    assert table.count("\n") == 1 + len(backtest.POLICIES)
