from dataclasses import dataclass
from decimal import Decimal


MILLION = Decimal("1000000")


class BudgetExceeded(Exception):
    pass


@dataclass(frozen=True)
class ModelPricing:
    input_rate: Decimal
    output_rate: Decimal

    def calculate(self, input_tokens, output_tokens):
        if input_tokens < 0 or output_tokens < 0:
            raise ValueError("Token counts cannot be negative")

        return (
            Decimal(input_tokens) * self.input_rate
            + Decimal(output_tokens) * self.output_rate
        ) / MILLION
