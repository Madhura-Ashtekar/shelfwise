"""Backtest: does the planning engine actually keep products in stock without hoarding?

Replays a year of simulated daily demand for one product through several ordering policies and
counts what happens. Orders arrive after the supplier's real lead time, and demand that finds an
empty shelf is lost (not back-ordered). Each policy only sees what a real planner would: past
*sales*, which are lower than demand on days the product was out of stock.

No database and no AI: the agent drafts what the engine recommends, so this measures the engine.
Run it with `python -m app.backtest` from backend/.

The demand is simulated, so the numbers show how the method behaves under realistic patterns,
not what it would save a specific brand.
"""

import math
import random
import statistics
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from app.planning import SERVICE_LEVEL_Z, PlanningInput, effective_lead_time, forecast, plan, round_up

START = date(2025, 1, 6)  # a Monday
WARMUP_DAYS = 120  # policies run but nothing is scored, so every policy starts the year settled
EVAL_DAYS = 364
REVIEW_EVERY_DAYS = 7  # a planner reviews orders once a week
FIRST_REVIEW_DAY = 56  # policies need some sales history first
BASE_DEMAND = 40.0  # units per day
LEAD_TIME_DAYS = 28  # what the supplier quotes, and what every policy plans with
CASE_PACK = 12
MOQ = 120
WEEKDAY = [0.9, 0.9, 0.95, 1.0, 1.05, 1.25, 0.95]  # Mon..Sun, busier weekends
SEEDS = 20


# --- Demand scenarios: expected units on day t (t = 0 is the first warm-up day) -------------


def _steady(t: int) -> float:
    return BASE_DEMAND


def _jump(t: int) -> float:
    """A channel takes off mid-year: demand steps up 60% and stays there (like an Amazon spike)."""
    return BASE_DEMAND * (1.6 if t >= WARMUP_DAYS + EVAL_DAYS // 2 else 1.0)


def _seasonal(t: int) -> float:
    """Yearly cycle, from 40% to 160% of normal, peaking in the run-up to the holidays."""
    peak = WARMUP_DAYS + 300
    return BASE_DEMAND * (1 + 0.6 * math.cos(2 * math.pi * (t - peak) / 365))


def _declining(t: int) -> float:
    """A product losing shelf space: demand falls steadily to 40% over the year."""
    scored = max(0, t - WARMUP_DAYS)
    return BASE_DEMAND * (1 - 0.6 * scored / EVAL_DAYS)


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    level: Callable[[int], float]
    late_supplier: bool = False


SCENARIOS = [
    Scenario("steady", "Steady demand", _steady),
    Scenario("jump", "Demand jumps 60% mid-year", _jump),
    Scenario("seasonal", "Yearly season, holiday peak", _seasonal),
    Scenario("declining", "Demand fades to 40%", _declining),
    Scenario("late_supplier", "Steady demand, 1 in 3 deliveries 1-3 weeks late", _steady, late_supplier=True),
]


# --- Ordering policies ---------------------------------------------------------------------


@dataclass
class State:
    today: date
    sales: list[float]  # what was sold each day so far: censored by stockouts
    on_hand: int
    on_order: int
    lead_times: list[int]  # actual lead time of each delivery received so far


Policy = Callable[[State], int]


def static_min_max() -> Policy:
    """The spreadsheet rule many small brands start with: a reorder point and order size set once
    from early sales, then left alone. Reorder at lead time + 2 weeks of cover, order 2 months."""
    params: dict[str, float] = {}

    def policy(s: State) -> int:
        if not params:
            params["avg"] = statistics.fmean(s.sales)
        avg = params["avg"]
        if s.on_hand + s.on_order <= avg * (LEAD_TIME_DAYS + 14):
            return max(round_up(avg * 60, CASE_PACK), MOQ)
        return 0

    return policy


def days_of_cover_rule() -> Policy:
    """A better spreadsheet rule, updated every week: keep (lead time + 2 weeks) of the last
    four weeks' average sales; when below it, order up to (lead time + 6 weeks)."""

    def policy(s: State) -> int:
        avg = statistics.fmean(s.sales[-28:])
        position = s.on_hand + s.on_order
        if position < avg * (LEAD_TIME_DAYS + 14):
            return max(round_up(avg * (LEAD_TIME_DAYS + 42) - position, CASE_PACK), MOQ)
        return 0

    return policy


def engine_v1() -> Policy:
    """The engine as it was before this backtest: reorder point = lead-time demand + safety stock
    for the lead time alone, order up to lead time + 14 days. Kept to show what the fix changed."""

    def policy(s: State) -> int:
        daily = [u for _, u in forecast(s.sales, s.today)]
        sigma = statistics.pstdev(s.sales[-28:])
        safety_stock = round(SERVICE_LEVEL_Z * sigma * math.sqrt(LEAD_TIME_DAYS))
        position = s.on_hand + s.on_order
        if position >= round(sum(daily[:LEAD_TIME_DAYS])) + safety_stock:
            return 0
        return max(round_up(sum(daily[: LEAD_TIME_DAYS + 14]) + safety_stock - position, CASE_PACK), MOQ)

    return policy


def engine(*, use_trend: bool = True, use_weekday: bool = True, learn_lead_time: bool = True) -> Callable[[], Policy]:
    """ShelfWise's planning engine (app.planning.plan), ordering its recommended quantity and
    learning the supplier's real lead time from deliveries, as the app does from received POs."""

    def make() -> Policy:
        def policy(s: State) -> int:
            observed = [float(x) for x in s.lead_times] if learn_lead_time else []
            lead, lead_std = effective_lead_time(LEAD_TIME_DAYS, observed)
            result = plan(
                PlanningInput(
                    history=s.sales,
                    as_of=s.today,
                    on_hand=s.on_hand,
                    on_order=s.on_order,
                    lead_time_days=lead,
                    case_pack=CASE_PACK,
                    moq=MOQ,
                    lead_time_std_days=lead_std,
                ),
                use_trend=use_trend,
                use_weekday=use_weekday,
            )
            return result.recommended_qty

        return policy

    return make


POLICIES: dict[str, Callable[[], Policy]] = {
    "Static min/max (set once)": static_min_max,
    "Days-of-cover rule (weekly)": days_of_cover_rule,
    "Engine before the backtest": engine_v1,
    "Engine, no trend or weekday": engine(use_trend=False, use_weekday=False),
    "ShelfWise engine": engine(),
}


# --- Simulation ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Outcome:
    demand: int
    sold: int
    stockout_days: int  # days with demand left unmet
    avg_on_hand: float  # units, end of day
    orders: int

    @property
    def fill_rate(self) -> float:
        return self.sold / self.demand if self.demand else 1.0


def simulate(scenario: Scenario, make_policy: Callable[[], Policy], seed: int) -> Outcome:
    # Demand and lead times come from their own generators, so every policy faces exactly the
    # same days and the same late deliveries.
    demand_rng = random.Random(f"{scenario.name}:{seed}:demand")  # noqa: S311 - simulation, not security
    lead_rng = random.Random(f"{scenario.name}:{seed}:lead")  # noqa: S311
    policy = make_policy()

    on_hand = int(BASE_DEMAND * 60)
    arrivals: dict[int, int] = {}
    placed: dict[int, list[int]] = {}  # arrival day -> days the orders arriving then were placed
    lead_times: list[int] = []
    sales: list[float] = []
    demand_total = sold_total = stockout_days = orders = 0
    on_hand_sum = 0.0

    for t in range(WARMUP_DAYS + EVAL_DAYS):
        today = START + timedelta(days=t)
        scored = t >= WARMUP_DAYS
        on_hand += arrivals.pop(t, 0)
        lead_times.extend(t - day for day in placed.pop(t, []))

        if t >= FIRST_REVIEW_DAY and (t - FIRST_REVIEW_DAY) % REVIEW_EVERY_DAYS == 0:
            on_order = sum(arrivals.values())
            qty = policy(State(today, sales, on_hand, on_order, lead_times))
            if qty > 0:
                lead = LEAD_TIME_DAYS + lead_rng.choice([-2, -1, 0, 0, 1, 2])
                if scenario.late_supplier and lead_rng.random() < 1 / 3:
                    lead += lead_rng.randint(7, 21)
                arrivals[t + lead] = arrivals.get(t + lead, 0) + qty
                placed.setdefault(t + lead, []).append(t)
                orders += scored

        expected = scenario.level(t) * WEEKDAY[today.weekday()]
        # Noisier than Poisson, as retail demand usually is.
        demand = max(0, round(demand_rng.gauss(expected, 1.5 * math.sqrt(expected))))
        sold = min(on_hand, demand)
        on_hand -= sold
        sales.append(float(sold))

        if scored:
            demand_total += demand
            sold_total += sold
            stockout_days += demand > sold
            on_hand_sum += on_hand

    return Outcome(demand_total, sold_total, stockout_days, on_hand_sum / EVAL_DAYS, orders)


@dataclass(frozen=True)
class Summary:
    scenario: str
    policy: str
    fill_rate: float  # share of demand served, over all seeds
    stockout_days: float  # per year, averaged over seeds
    stock_days: float  # average stock on hand, in days of average demand
    orders: float  # purchase orders per year

    @property
    def lost_sales_pct(self) -> float:
        return 100 * (1 - self.fill_rate)


def run(seeds: int = SEEDS, scenarios: list[Scenario] = SCENARIOS) -> list[Summary]:
    rows = []
    for scenario in scenarios:
        for name, make_policy in POLICIES.items():
            outcomes = [simulate(scenario, make_policy, seed) for seed in range(seeds)]
            demand = sum(o.demand for o in outcomes)
            avg_daily_demand = demand / (EVAL_DAYS * seeds)
            rows.append(
                Summary(
                    scenario=scenario.name,
                    policy=name,
                    fill_rate=sum(o.sold for o in outcomes) / demand,
                    stockout_days=statistics.fmean(o.stockout_days for o in outcomes),
                    stock_days=statistics.fmean(o.avg_on_hand for o in outcomes) / avg_daily_demand,
                    orders=statistics.fmean(o.orders for o in outcomes),
                )
            )
    return rows


def markdown(rows: list[Summary]) -> str:
    descriptions = {s.name: s.description for s in SCENARIOS}
    lines = [
        "| Scenario | Policy | Sales lost | Stockout days / year | Avg. stock (days) | Orders / year |",
        "|---|---|--:|--:|--:|--:|",
    ]
    previous = None
    for r in rows:
        label = descriptions[r.scenario] if r.scenario != previous else ""
        previous = r.scenario
        policy = f"**{r.policy}**" if r.policy == "ShelfWise engine" else r.policy
        cells = [label, policy, f"{r.lost_sales_pct:.1f}%", f"{r.stockout_days:.0f}", f"{r.stock_days:.0f}"]
        lines.append("| " + " | ".join([*cells, f"{r.orders:.0f}"]) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else SEEDS
    print(markdown(run(seeds)))
    print(f"\n{seeds} simulated years per scenario and policy.")
