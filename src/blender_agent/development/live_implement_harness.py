"""Live ModelGateway harness for Experiment 20A implementation demos (one billed request)."""
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from blender_agent.agents.supervised import quote_paid_request_from_snapshot
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.official_pricing import SOURCE, verify_configured_pricing
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing
from blender_agent.config import LEDGER_PATH, load_config
from blender_agent.development.implementation_context import build_bounded_implementation_context
from blender_agent.development.patch_provider import (
    ModelPatchProvider,
    _DEFAULT_MAX_OUTPUT_TOKENS,
    build_patch_prompt,
)
from blender_agent.development.specifications import DevelopmentError
from blender_agent.llm.gateway import ModelGateway, ModelResponse
from blender_agent.llm.openai_provider import OpenAIProvider

USABLE_BUDGET_FRACTION = Decimal("0.90")
LIVE_IMPLEMENT_MAX_MODEL_REQUESTS = 1

SYNTHETIC_DEMO_APP_SOURCE = (
    "# Synthetic disposable demo source for live patch generation (no secrets).\n"
    "print('hello')\n"
)

LIVE_IMPLEMENT_ALLOWED_PATHS = ("src/app.py",)
LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL = "world"

LIVE_IMPLEMENT_TASK_INSTRUCTION = (
    "Change only src/app.py so executing that file prints the string literal "
    f"'{LIVE_IMPLEMENT_EXPECTED_PRINT_LITERAL}' and nothing else. "
    "The file must contain a single print() call with that string constant."
)


class _OneShotProvider:
    """Wrap a text provider so at most one generate() call is allowed."""

    def __init__(self, inner: Any):
        self._inner = inner
        self.model = getattr(inner, "model", "")
        self._used = False

    async def generate(self, prompt: str, max_output_tokens: int) -> ModelResponse:
        if self._used:
            raise DevelopmentError("live_implement_request_limit_exceeded")
        self._used = True
        return await self._inner.generate(prompt, max_output_tokens)


def shared_spending_ledger_path(*, project_root: Path) -> Path:
    """Return the persistent project ledger used for billed live implement demos."""
    path = (project_root / LEDGER_PATH).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _positive_decimal(value: object, name: str) -> Decimal:
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as error:
        raise ValueError(f"Invalid {name}") from error
    if not number.is_finite() or number <= 0:
        raise ValueError(f"Invalid {name}")
    return number


def live_implement_pricing_snapshot(
    ledger_path: Path,
    *,
    config_loader: Callable[[], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Verify configured OpenAI rates against official pricing and ledger availability."""
    config = (config_loader or load_config)()
    model = (config.get("OPENAI_MODEL") or "").strip()
    if not model:
        raise ValueError("Missing configuration: OPENAI_MODEL")
    if not (config.get("OPENAI_API_KEY") or "").strip():
        raise ValueError("Missing configuration: OPENAI_API_KEY")
    input_rate = _positive_decimal(config.get("OPENAI_INPUT_RATE"), "OPENAI_INPUT_RATE")
    output_rate = _positive_decimal(config.get("OPENAI_OUTPUT_RATE"), "OPENAI_OUTPUT_RATE")
    official = verify_configured_pricing(model, input_rate, output_rate)
    budget = _positive_decimal(config.get("OPENAI_BUDGET_USD"), "OPENAI_BUDGET_USD")
    usable = budget * USABLE_BUDGET_FRACTION
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    totals = SpendingLedger(ledger_path).totals()
    spent = totals["spent"]
    reserved = totals["reserved"]
    available = usable - spent - reserved
    snapshot: dict[str, Any] = {
        "model": model,
        "input_rate": str(official.input_rate),
        "output_rate": str(official.output_rate),
        "configured_input_rate": str(input_rate),
        "configured_output_rate": str(output_rate),
        "pricing_source": SOURCE,
        "pricing_verified": True,
        "budget_usd": str(budget),
        "usable_limit_usd": str(usable),
        "ledger_path": str(ledger_path),
        "spent_usd": str(spent),
        "reserved_usd": str(reserved),
        "limit_usd": str(usable),
        "available_usd": str(available),
    }
    if available <= 0:
        raise BudgetExceeded("Ledger has no remaining usable budget for live implement demo")
    return snapshot


def create_live_model_patch_provider(
    *,
    project_root: Path,
    approve: Callable[[str], bool],
    config_loader: Callable[[], dict[str, str]] | None = None,
    max_output_tokens: int = _DEFAULT_MAX_OUTPUT_TOKENS,
    diagnostics_path: Path | None = None,
) -> tuple[ModelPatchProvider, SpendingLedger]:
    ledger_path = shared_spending_ledger_path(project_root=project_root)
    snapshot = live_implement_pricing_snapshot(ledger_path, config_loader=config_loader)
    config = (config_loader or load_config)()
    inner = OpenAIProvider(
        api_key=config["OPENAI_API_KEY"],
        model=config["OPENAI_MODEL"],
    )
    provider = _OneShotProvider(inner)
    ledger = SpendingLedger(ledger_path)
    gateway = ModelGateway(
        provider,
        ledger,
        ModelPricing(Decimal(snapshot["input_rate"]), Decimal(snapshot["output_rate"])),
        model=snapshot["model"],
        limit=Decimal(snapshot["usable_limit_usd"]),
    )

    def preflight() -> dict[str, Any]:
        return live_implement_pricing_snapshot(ledger_path, config_loader=config_loader)

    model_provider = ModelPatchProvider(
        gateway,
        approve=approve,
        preflight=preflight,
        max_output_tokens=max_output_tokens,
        diagnostics_path=diagnostics_path,
    )
    return model_provider, ledger


def bounded_live_implement_patch_estimate(
    repo_root: Path,
    *,
    project_root: Path,
    source_files: tuple[str, ...],
    config_loader: Callable[[], dict[str, str]] | None = None,
    task_instruction: str = LIVE_IMPLEMENT_TASK_INSTRUCTION,
    max_context_bytes: int = 100_000,
    max_output_tokens: int = _DEFAULT_MAX_OUTPUT_TOKENS,
) -> dict[str, Any]:
    """Upper bound for exactly one live patch-generation request in the demo workflow."""
    ledger_path = shared_spending_ledger_path(project_root=project_root)
    context = build_bounded_implementation_context(
        repo_root,
        instruction=task_instruction,
        source_files=list(source_files),
        max_total_bytes=max_context_bytes,
    )
    prompt = build_patch_prompt(context)
    snapshot = live_implement_pricing_snapshot(ledger_path, config_loader=config_loader)
    quote = quote_paid_request_from_snapshot(
        prompt,
        snapshot,
        max_output_tokens=max_output_tokens,
    )
    return {
        **snapshot,
        **quote,
        "billing_mode": "live",
        "actual_spending": False,
        "max_model_requests": LIVE_IMPLEMENT_MAX_MODEL_REQUESTS,
        "estimated_maximum_cost_usd": quote["estimated_cost_usd"],
        "note": "Estimate only; no API request until --live run with explicit approval.",
    }


def offline_simulated_patch_estimate(*, max_output_tokens: int = _DEFAULT_MAX_OUTPUT_TOKENS) -> dict[str, Any]:
    """Document the offline demo's fixed mock token profile (not paid usage)."""
    pricing = ModelPricing(Decimal("2"), Decimal("10"))
    cost = pricing.calculate(30, max_output_tokens)
    return {
        "billing_mode": "simulated",
        "actual_spending": False,
        "max_model_requests": 1,
        "estimated_input_tokens": 30,
        "max_output_tokens": max_output_tokens,
        "estimated_maximum_cost_usd": str(cost),
        "gateway_model": "offline-simulated-patch",
        "note": "Mock gateway profile from offline_model_harness; no paid API usage.",
    }


def live_patch_billing_summary(usage: dict[str, Any]) -> dict[str, Any]:
    return {
        "billing_mode": "live",
        "actual_spending": True,
        "github_metadata_mode": "simulated",
        "ledger_mode": "shared_persistent",
        "note": (
            "Billed OpenAI text request via the shared spending ledger (LEDGER_PATH); "
            "PR/finish metadata remain simulated unless using a real gh integration."
        ),
        **usage,
    }