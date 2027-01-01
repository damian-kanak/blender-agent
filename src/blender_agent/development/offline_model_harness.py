"""Disposable ModelGateway + ledger harness for offline development demos."""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import ModelPricing
from blender_agent.development.patch_provider import ModelPatchProvider, development_pricing_preflight
from blender_agent.llm.gateway import ModelGateway, ModelResponse


def create_disposable_model_patch_provider(
    ledger_path: Path,
    *,
    patch_text: str,
    input_tokens: int = 30,
    output_tokens: int = 80,
    approve: Callable[[str], bool] | None = None,
    limit_usd: str = "1",
    diagnostics_path: Path | None = None,
) -> tuple[ModelPatchProvider, SpendingLedger]:
    provider = SimpleNamespace(
        generate=AsyncMock(return_value=ModelResponse(patch_text, input_tokens, output_tokens)),
    )
    pricing = ModelPricing(Decimal("2"), Decimal("10"))
    ledger = SpendingLedger(ledger_path)
    gateway = ModelGateway(
        provider,
        ledger,
        pricing,
        model="offline-simulated-patch",
        limit=Decimal(limit_usd),
    )
    model_provider = ModelPatchProvider(
        gateway,
        approve=approve or (lambda _question: True),
        preflight=development_pricing_preflight(gateway),
        diagnostics_path=diagnostics_path,
    )
    return model_provider, ledger


def simulated_patch_billing_summary(usage: dict) -> dict:
    """Label mock gateway ledger usage as simulated, not paid API spending."""
    return {
        "billing_mode": "simulated",
        "actual_spending": False,
        "gateway_model": "offline-simulated-patch",
        "note": "Disposable SpendingLedger and mocked ModelGateway; no paid API usage.",
        **usage,
    }