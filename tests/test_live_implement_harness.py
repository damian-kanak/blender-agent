"""Live implement demo harness (Experiment 20A A5)."""
from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.development.live_implement_harness import (
    LIVE_IMPLEMENT_MAX_MODEL_REQUESTS,
    SYNTHETIC_DEMO_APP_SOURCE,
    bounded_live_implement_patch_estimate,
    live_implement_pricing_snapshot,
    offline_simulated_patch_estimate,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.llm.gateway import ModelResponse
from examples.offline_development_e2e_demo import create_disposable_coordination_repo, isolated_demo_environment

VALID_CONFIG = {
    "OPENAI_API_KEY": "sk-test",
    "OPENAI_MODEL": "gpt-6-luna",
    "OPENAI_INPUT_RATE": "0.10",
    "OPENAI_OUTPUT_RATE": "0.50",
    "OPENAI_BUDGET_USD": "1.00",
}


@pytest.fixture
def synthetic_repo(tmp_path: Path):
    with isolated_demo_environment():
        root = create_disposable_coordination_repo(
            tmp_path,
            branch="experiment-20a-live-estimate",
            app_source=SYNTHETIC_DEMO_APP_SOURCE,
        )
        yield root


def test_offline_simulated_estimate_documents_one_request_cap():
    estimate = offline_simulated_patch_estimate()
    assert estimate["billing_mode"] == "simulated"
    assert estimate["actual_spending"] is False
    assert estimate["max_model_requests"] == LIVE_IMPLEMENT_MAX_MODEL_REQUESTS
    assert Decimal(estimate["estimated_maximum_cost_usd"]) > 0


def test_live_estimate_uses_verified_pricing_and_bounded_single_request(synthetic_repo: Path, tmp_path: Path):
    ledger = tmp_path / "estimate_ledger.json"
    estimate = bounded_live_implement_patch_estimate(
        synthetic_repo,
        source_files=("src/app.py",),
        ledger_path=ledger,
        config_loader=lambda: VALID_CONFIG,
    )
    assert estimate["pricing_verified"] is True
    assert estimate["max_model_requests"] == 1
    assert estimate["billing_mode"] == "live"
    assert estimate["actual_spending"] is False
    assert estimate["estimated_maximum_cost_usd"] == estimate["estimated_cost_usd"]


def test_live_pricing_snapshot_rejects_empty_available_budget(tmp_path: Path):
    ledger = tmp_path / "empty.json"
    with patch("blender_agent.development.live_implement_harness.SpendingLedger") as ledger_cls:
        ledger_cls.return_value.totals.return_value = {
            "spent": Decimal("0.90"),
            "reserved": Decimal("0.10"),
        }
        with pytest.raises(BudgetExceeded):
            live_implement_pricing_snapshot(ledger, config_loader=lambda: VALID_CONFIG)


def test_one_shot_provider_blocks_second_generate():
    from blender_agent.development.live_implement_harness import _OneShotProvider

    inner = SimpleNamespace(
        model="test",
        generate=AsyncMock(return_value=ModelResponse("ok", 1, 1)),
    )
    wrapped = _OneShotProvider(inner)

    async def _double_call():
        await wrapped.generate("p", 32)
        await wrapped.generate("p", 32)

    with pytest.raises(DevelopmentError, match="live_implement_request_limit_exceeded"):
        asyncio.run(_double_call())


def app_patch_text() -> str:
    return (
        "diff --git a/src/app.py b/src/app.py\n"
        "--- a/src/app.py\n"
        "+++ b/src/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-print('hello')\n"
        "+print('world')\n"
    )