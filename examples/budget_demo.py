from decimal import Decimal

from blender_agent.budget.guard import BudgetGuard
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing


def main():

    pricing = ModelPricing(
        input_rate=Decimal("2.00"),
        output_rate=Decimal("10.00")
    )

    guard = BudgetGuard(
        limit="0.10",
        pricing=pricing
    )

    for request in range(1, 11):

        print(f"\nRequest #{request}")

        try:
            reservation = guard.reserve(
                input_tokens=5000,
                max_output_tokens=1000
            )

            print("Request authorised")

        except BudgetExceeded as error:
            print(error)
            break

        # Simulated API response
        actual_input = 5000
        actual_output = 800

        cost = guard.settle(
            reservation,
            input_tokens=actual_input,
            output_tokens=actual_output
        )

        print(f"Actual cost: ${cost:.6f}")

        guard.report()

    print("\nAgent stopped.")
    guard.report()


if __name__ == "__main__":
    main()