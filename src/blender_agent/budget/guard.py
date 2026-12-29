from decimal import Decimal
from uuid import uuid4

from blender_agent.budget.pricing import BudgetExceeded, ModelPricing


class BudgetGuard:

    def __init__(
        self,
        limit,
        pricing,
        safety_margin=Decimal("0.10")
    ):
        self.limit = Decimal(str(limit))
        self.pricing = pricing
        self.safety_margin = safety_margin

        self.spent = Decimal("0")
        self.reservations = {}
        self.completed_requests = 0

    @property
    def reserved(self):
        return sum(
            self.reservations.values(),
            Decimal("0")
        )

    @property
    def remaining(self):
        return self.limit - self.spent - self.reserved

    @property
    def usable_limit(self):
        return self.limit * (1 - self.safety_margin)

    @property
    def available(self):
        return max(
            Decimal("0"),
            self.usable_limit - self.spent - self.reserved
        )

    def reserve(self, input_tokens, max_output_tokens):

        estimated_cost = self.pricing.calculate(
            input_tokens,
            max_output_tokens
        )

        projected_cost = (
            self.spent
            + self.reserved
            + estimated_cost
        )

        if projected_cost > self.usable_limit:
            raise BudgetExceeded(
                f"Request blocked. "
                f"Estimated cost: ${estimated_cost:.6f}. "
                f"Remaining budget: ${self.remaining:.6f}"
            )

        reservation_id = str(uuid4())
        self.reservations[reservation_id] = estimated_cost

        return reservation_id

    def settle(
        self,
        reservation_id,
        input_tokens,
        output_tokens
    ):
        actual_cost = self.pricing.calculate(
            input_tokens,
            output_tokens
        )

        self.reservations.pop(reservation_id)

        self.spent += actual_cost
        self.completed_requests += 1

        return actual_cost

    def report(self):
        print("\n--- BUDGET REPORT ---")
        print(f"Available:  ${self.available:.6f}")
        print(f"Limit:      ${self.limit:.6f}")
        print(f"Usable:     ${self.usable_limit:.6f}")
        print(f"Spent:      ${self.spent:.6f}")
        print(f"Reserved:   ${self.reserved:.6f}")
        print(f"Remaining:  ${self.remaining:.6f}")
        print(f"Requests:   {self.completed_requests}")
