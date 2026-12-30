"""Official OpenAI Standard short-context rates used for paid preflight."""
from decimal import Decimal

from blender_agent.budget.pricing import ModelPricing

# Source: https://developers.openai.com/api/docs/pricing
# Standard rates for prompts up to 272,000 input tokens, checked 2026-12-30.
SOURCE = "https://developers.openai.com/api/docs/pricing"
STANDARD_SHORT = {
    "gpt-6.3-astra": ModelPricing(Decimal("8.00"), Decimal("40.00")),
    "gpt-6.2-sol": ModelPricing(Decimal("2.00"), Decimal("10.00")),
    "gpt-6.1-terra": ModelPricing(Decimal("1.00"), Decimal("5.00")),
    "gpt-6-luna": ModelPricing(Decimal("0.10"), Decimal("0.50")),
}


def official_pricing(model):
    try:
        return STANDARD_SHORT[model]
    except KeyError as error:
        raise ValueError(f"No verified official pricing for {model}") from error


def verify_configured_pricing(model, input_rate, output_rate):
    official = official_pricing(model)
    configured = ModelPricing(Decimal(str(input_rate)), Decimal(str(output_rate)))
    if (configured.input_rate != official.input_rate
            or configured.output_rate != official.output_rate):
        raise ValueError("Configured pricing does not match official documentation")
    return official
