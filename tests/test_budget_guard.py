from decimal import Decimal

import pytest

from blender_agent.budget.guard import BudgetGuard
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing


@pytest.fixture
def guard():
    return BudgetGuard(
        limit="0.10",
        pricing=ModelPricing(
            input_rate=Decimal("2.00"),
            output_rate=Decimal("10.00")
        )
    )


def test_cost_calculation(guard):
    cost = guard.pricing.calculate(5000, 1000)
    assert cost == Decimal("0.02")


def test_reservation(guard):
    guard.reserve(5000, 1000)

    assert guard.reserved == Decimal("0.02")
    assert guard.spent == Decimal("0")


def test_settlement(guard):
    reservation = guard.reserve(5000, 1000)

    guard.settle(reservation, 5000, 800)

    assert guard.spent == Decimal("0.018")
    assert guard.reserved == Decimal("0")


def test_budget_exceeded(guard):
    for _ in range(4):
        reservation = guard.reserve(5000, 1000)
        guard.settle(reservation, 5000, 800)

    with pytest.raises(BudgetExceeded):
        guard.reserve(5000, 1000)


def test_multiple_reservations(guard):
    for _ in range(4):
        guard.reserve(5000, 1000)

    with pytest.raises(BudgetExceeded):
        guard.reserve(5000, 1000)


def test_negative_tokens(guard):
    with pytest.raises(ValueError):
        guard.reserve(-1000, 1000)