from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.llm.token_estimator import TokenEstimator


@dataclass
class ModelResponse:
    text: str
    input_tokens: int
    output_tokens: int


class ModelProvider(Protocol):

    async def generate(
        self,
        prompt: str,
        max_output_tokens: int
    ) -> ModelResponse:
        ...


class ModelGateway:

    def __init__(
        self,
        provider: ModelProvider,
        ledger: SpendingLedger,
        pricing: ModelPricing,
        model: str,
        limit: Decimal
    ):
        self.provider = provider
        self.ledger = ledger
        self.pricing = pricing
        self.model = model
        self.limit = limit
        self.estimator = TokenEstimator()

    async def generate(
        self,
        agent: str,
        prompt: str,
        max_output_tokens: int
    ) -> ModelResponse:

        estimated_input_tokens = self.estimator.estimate(prompt)

        print(f"Estimated input tokens: {estimated_input_tokens}")

        estimated_cost = self.pricing.calculate(
            estimated_input_tokens,
            max_output_tokens
        )

        request_id = self.ledger.reserve(
            agent=agent,
            model=self.model,
            cost=estimated_cost,
            usable_limit=self.limit
        )

        response = await self.provider.generate(
            prompt,
            max_output_tokens
        )

        actual_cost = self.pricing.calculate(
            response.input_tokens,
            response.output_tokens
        )

        self.ledger.settle(
            request_id,
            actual_cost
        )

        print(f"Request cost: ${actual_cost:.6f}")
        print(f"Ledger: {self.ledger.totals()}")

        return response