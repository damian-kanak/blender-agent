import asyncio

from decimal import Decimal

from blender_agent.budget_guard import (
    ModelPricing,
    BudgetExceeded
)
from blender_agent.spending_ledger import SpendingLedger
from blender_agent.model_gateway import ModelGateway
from blender_agent.mock_provider import MockProvider


async def main():

    provider = MockProvider()

    gateway = ModelGateway(
        provider=provider,
        ledger=SpendingLedger("data/gateway_demo.db"),
        pricing=ModelPricing(
            input_rate=Decimal("2.00"),
            output_rate=Decimal("10.00")
        ),
        model="simulated-model",
        limit=Decimal("0.09")
    )

    for iteration in range(1, 11):

        print(f"\nIteration #{iteration}")

        try:

            response = await gateway.generate(
                agent="modeller",
                prompt="Create a motorcycle wheel",
                #estimated_input_tokens=5000,
                max_output_tokens=1000
            )

            print(response.text)

        except BudgetExceeded as error:

            print(f"Agent stopped: {error}")
            break

    print(f"\nProvider calls: {provider.calls}")


if __name__ == "__main__":
    asyncio.run(main())