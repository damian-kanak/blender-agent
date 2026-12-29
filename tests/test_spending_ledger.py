from decimal import Decimal

import pytest

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import BudgetExceeded


def test_persistence(tmp_path):

    path = tmp_path / "test.db"

    ledger = SpendingLedger(path)

    request = ledger.reserve(
        "modeller", "test", "0.02", "0.09"
    )

    ledger.settle(request, "0.018")

    restarted = SpendingLedger(path)

    assert restarted.totals()["spent"] == Decimal("0.018")


def test_reservation_survives_restart(tmp_path):

    path = tmp_path / "test.db"

    ledger = SpendingLedger(path)

    ledger.reserve(
        "modeller", "test", "0.02", "0.09"
    )

    restarted = SpendingLedger(path)

    assert restarted.totals()["reserved"] == Decimal("0.02")


def test_shared_budget(tmp_path):

    path = tmp_path / "test.db"

    planner = SpendingLedger(path)
    modeller = SpendingLedger(path)

    planner.reserve(
        "planner", "test", "0.06", "0.09"
    )

    with pytest.raises(BudgetExceeded):

        modeller.reserve(
            "modeller", "test", "0.04", "0.09"
        )


def test_double_settlement(tmp_path):

    ledger = SpendingLedger(tmp_path / "test.db")

    request = ledger.reserve(
        "modeller", "test", "0.02", "0.09"
    )

    ledger.settle(request, "0.018")

    with pytest.raises(ValueError):
        ledger.settle(request, "0.018")