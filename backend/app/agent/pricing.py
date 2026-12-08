"""Model prices, shared by the eval report and the run history so both show the same cost.

USD per 1M tokens, paid tier, from https://ai.google.dev/gemini-api/docs/pricing (read 2026-12-07).
The output price includes thinking tokens. None = free on the API with no paid tier (Gemma).
"""

from datetime import date

PRICES: dict[str, tuple[float, float] | None] = {
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemma-4-31b-it": None,
    "gemma-4-26b-a4b-it": None,
}
# Announced price changes taking effect on 2027-01-01 (same source and date).
PRICES_2027: dict[str, tuple[float, float]] = {
    "gemini-3.6-flash": (1.50, 7.50),
    "gemini-3.8-flash": (1.50, 7.50),
}
PRICES_2027_FROM = date(2027, 1, 1)


def run_cost_usd(model: str | None, input_tokens: int, output_tokens: int, on: date | None = None) -> float | None:
    """What a run's tokens cost at paid-tier prices on a date; None if the model has no paid price."""
    if not model:
        return 0.0
    price = PRICES.get(model)
    if on and on >= PRICES_2027_FROM and model in PRICES_2027:
        price = PRICES_2027[model]
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1e6
