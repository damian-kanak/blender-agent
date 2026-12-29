import asyncio
from decimal import Decimal

from dotenv import dotenv_values

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.llm.gateway import ModelGateway
from blender_agent.llm.openai_provider import OpenAIProvider


async def main():

    config = dotenv_values(".env")

    required_fields = [
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_INPUT_RATE",
    "OPENAI_OUTPUT_RATE",
    "OPENAI_BUDGET_USD"
    ]

    for field in required_fields:
        if not config.get(field, "").strip():
            raise ValueError(
                f"Missing configuration: {field}"
            )

    model = config["OPENAI_MODEL"]

    provider = OpenAIProvider(
        api_key=config["OPENAI_API_KEY"],
        model=model
    )

    pricing = ModelPricing(
        input_rate=Decimal(config["OPENAI_INPUT_RATE"]),
        output_rate=Decimal(config["OPENAI_OUTPUT_RATE"])
    )

    budget = Decimal(config["OPENAI_BUDGET_USD"])

    gateway = ModelGateway(
        provider=provider,
        ledger=SpendingLedger("data/openai_spending.db"),
        pricing=pricing,
        model=model,
        limit=budget * Decimal("0.90")
    )

    prompt = (
        "Generate concise Blender Python code "
        "to create a motorcycle wheel using a torus "
        "for the tyre and a cylinder for the rim. "
        "Do not execute anything."
    )

    response = await gateway.generate(
        agent="modeller",
        prompt=prompt,
        max_output_tokens=2000
    )

    print("\n--- MODEL RESPONSE ---")
    print(response.text)

    print("\n--- TOKEN USAGE ---")
    print(f"Input:  {response.input_tokens}")
    print(f"Output: {response.output_tokens}")

    print("\n--- SPENDING ---")
    print(gateway.ledger.totals())


if __name__ == "__main__":
    asyncio.run(main())