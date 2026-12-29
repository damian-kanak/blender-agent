from decimal import Decimal

from blender_agent.spending_ledger import SpendingLedger
from blender_agent.budget_guard import BudgetExceeded


def main():

    ledger = SpendingLedger("data/spending.db")

    limit = Decimal("0.09")

    print("Starting agent")
    print("Existing balance:", ledger.totals())

    try:

        request_id = ledger.reserve(
            agent="modeller",
            model="simulated-model",
            cost="0.020",
            usable_limit=limit
        )

        print("Request authorised")

        # Simulated API execution

        ledger.settle(
            request_id,
            actual_cost="0.018"
        )

        print("Request settled")

    except BudgetExceeded as error:

        print("Request blocked:", error)

    print("Final balance:", ledger.totals())
    print("Agent stopped")


if __name__ == "__main__":
    main()