import asyncio
from decimal import Decimal

import pytest

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.llm.gateway import ModelGateway
from blender_agent.llm.mock_provider import MockProvider


def test_gateway_blocks_provider(tmp_path):

    async def scenario():

        provider = MockProvider()

        gateway = ModelGateway(
            provider=provider,
            ledger=SpendingLedger(tmp_path / "test.db"),
            pricing=ModelPricing(
                input_rate=Decimal("2.00"),
                output_rate=Decimal("10.00")
            ),
            model="simulated-model",
            limit=Decimal("0.09")
        )

        prompt = "Create a motorcycle wheel"

        for _ in range(10):

            await gateway.generate(
                agent="modeller",
                prompt=prompt,
                max_output_tokens=1000
            )

        assert provider.calls == 10

        with pytest.raises(BudgetExceeded):

            await gateway.generate(
                agent="modeller",
                prompt=prompt,
                max_output_tokens=1000
            )

        assert provider.calls == 10

        assert gateway.ledger.totals()["spent"] == (
            Decimal("0.080080")
        )

        assert gateway.ledger.totals()["reserved"] == (
            Decimal("0")
        )

    asyncio.run(scenario())