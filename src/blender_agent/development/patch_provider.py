"""Model-backed unified-diff generation for Experiment 20A stage A2."""
from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from blender_agent.agents.supervised import (
    apply_verified_pricing,
    quote_paid_request_from_snapshot,
)
from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.development.implementation_context import BoundedImplementationContext
from blender_agent.development.patch import (
    PatchInspection,
    inspect_unified_diff,
    validate_patch_against_scope,
)
from blender_agent.development.model_patch_diagnostics import write_model_patch_diagnostics
from blender_agent.development.specifications import DevelopmentError
from blender_agent.llm.gateway import ModelGateway, ModelResponse

_APPROVE_QUESTION = (
    "Remaining usable budget ${available}. Estimated request cost ${estimate} "
    "({input_tokens} estimated input tokens, {max_output} max output tokens). "
    "Authorize one billed text request for patch generation?"
)
_REQUIRED_PREFLIGHT_KEYS = frozenset({
    "model",
    "input_rate",
    "output_rate",
    "available_usd",
})
_AGENT_ID = "dev-patch-generator"
_DEFAULT_MAX_OUTPUT_TOKENS = 4096
_DIFF_FENCE = re.compile(r"```(?:diff)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_ZERO_USAGE: dict[str, Any] = {
    "paid_responses": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "settled_cost_usd": "0",
    "gateway_called": False,
    "patch_validated": False,
}


def build_patch_prompt(context: BoundedImplementationContext) -> str:
    sections = [
        "Return only a valid unified git diff in POSIX patch format that implements the task.",
        "The response must start with a line: diff --git a/<path> b/<path>",
        "Include --- and +++ file headers and @@ hunk headers for each changed file.",
        "Do not include prose, commentary, or markdown code fences outside the diff.",
        f"Task:\n{context.instruction.strip()}",
        "Current source files:",
    ]
    for entry in context.source_files:
        sections.append(f"--- {entry.path} ---\n{entry.content}")
    return "\n\n".join(sections)


def extract_unified_diff(text: str) -> str:
    payload = text.strip()
    fenced = _DIFF_FENCE.search(payload)
    if fenced:
        payload = fenced.group(1).strip()
    if not payload.startswith("diff --git"):
        raise DevelopmentError("invalid_patch")
    return payload if payload.endswith("\n") else payload + "\n"


def development_pricing_preflight(
    gateway: ModelGateway,
) -> Callable[[], dict[str, Any]]:
    """Build a ledger-backed pricing snapshot for development patch requests."""

    def preflight() -> dict[str, Any]:
        totals = gateway.ledger.totals()
        spent = totals["spent"]
        reserved = totals["reserved"]
        available = gateway.limit - spent - reserved
        return {
            "model": gateway.model,
            "input_rate": str(gateway.pricing.input_rate),
            "output_rate": str(gateway.pricing.output_rate),
            "limit_usd": str(gateway.limit),
            "spent_usd": str(spent),
            "reserved_usd": str(reserved),
            "available_usd": str(available),
        }

    return preflight


class ModelPatchProvider:
    """Async, model-agnostic patch provider over bounded implementation context."""

    def __init__(
        self,
        gateway: ModelGateway,
        approve: Callable[[str], bool],
        *,
        preflight: Callable[[], dict[str, Any]] | None = None,
        max_output_tokens: int = _DEFAULT_MAX_OUTPUT_TOKENS,
        diagnostics_path: Path | None = None,
    ):
        self.gateway = gateway
        self.approve = approve
        self.preflight = preflight
        self.max_output_tokens = max_output_tokens
        self._diagnostics_path = diagnostics_path
        self._usage = dict(_ZERO_USAGE)

    def patch_usage(self) -> dict[str, Any]:
        return dict(self._usage)

    async def generate_patch(
        self,
        context: BoundedImplementationContext,
        *,
        repo_root: Path,
        allowed_paths: list[str],
        max_loc_delta: int,
    ) -> tuple[str, PatchInspection]:
        """Request, validate and return a unified diff without applying it."""
        prompt = build_patch_prompt(context)
        quote = self._quote_request(prompt)
        question = self._approval_question(quote)
        if not self.approve(question):
            raise PermissionError("patch_approval_declined")

        apply_verified_pricing(self.gateway, quote)

        response = await self.gateway.generate(
            agent=_AGENT_ID,
            prompt=prompt,
            max_output_tokens=self.max_output_tokens,
        )
        self._record_gateway_response(response, quote)

        try:
            patch_text = extract_unified_diff(response.text)
            inspection = inspect_unified_diff(patch_text, repo_root=repo_root)
            validate_patch_against_scope(
                inspection,
                allowed_paths=allowed_paths,
                max_loc_delta=max_loc_delta,
                repo_root=repo_root,
            )
        except DevelopmentError as error:
            self._usage["patch_validated"] = False
            self._usage["patch_validation_failure"] = str(error)
            self._persist_patch_diagnostics(response, str(error))
            raise
        self._usage["patch_validated"] = True
        return patch_text, inspection

    def _persist_patch_diagnostics(self, response: ModelResponse, failure_reason: str) -> None:
        if self._diagnostics_path is None:
            return
        write_model_patch_diagnostics(
            self._diagnostics_path,
            raw_model_response=response.text,
            validation_failure=failure_reason,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        self._usage["patch_diagnostics_path"] = str(self._diagnostics_path)

    def _quote_request(self, prompt: str) -> dict[str, Any]:
        if self.preflight is None:
            raise DevelopmentError("pricing_preflight_required")
        snapshot = self.preflight()
        _validate_pricing_preflight(snapshot)
        quote = quote_paid_request_from_snapshot(
            prompt,
            snapshot,
            max_output_tokens=self.max_output_tokens,
        )
        quote["pricing_preflight"] = snapshot
        return quote

    def _approval_question(self, quote: dict[str, Any]) -> str:
        return _APPROVE_QUESTION.format(
            available=quote["available_usd"],
            estimate=quote["estimated_cost_usd"],
            input_tokens=quote["estimated_input_tokens"],
            max_output=quote["max_output_tokens"],
        )

    def _record_gateway_response(
        self,
        response: ModelResponse,
        quote: dict[str, Any],
    ) -> None:
        cost = self.gateway.pricing.calculate(response.input_tokens, response.output_tokens)
        self._usage = {
            "paid_responses": self._usage["paid_responses"] + 1,
            "input_tokens": self._usage["input_tokens"] + response.input_tokens,
            "output_tokens": self._usage["output_tokens"] + response.output_tokens,
            "settled_cost_usd": str(
                Decimal(self._usage["settled_cost_usd"]) + cost
            ),
            "gateway_called": True,
            "patch_validated": False,
        }
        self._usage["estimated_cost_usd"] = quote["estimated_cost_usd"]
        self._usage["available_usd"] = quote["available_usd"]


def _validate_pricing_preflight(snapshot: object) -> None:
    if not isinstance(snapshot, dict):
        raise DevelopmentError("invalid_pricing_preflight")
    missing = _REQUIRED_PREFLIGHT_KEYS - set(snapshot)
    if missing:
        raise DevelopmentError("invalid_pricing_preflight")
    model = snapshot.get("model")
    if not isinstance(model, str) or not model.strip():
        raise DevelopmentError("invalid_pricing_preflight")
    _positive_finite_rate(snapshot["input_rate"])
    _positive_finite_rate(snapshot["output_rate"])
    _non_negative_finite_amount(snapshot["available_usd"])


def _positive_finite_rate(raw: object) -> Decimal:
    if not isinstance(raw, str) or not raw.strip():
        raise DevelopmentError("invalid_pricing_preflight")
    value = Decimal(raw)
    if not value.is_finite() or value <= 0:
        raise DevelopmentError("invalid_pricing_preflight")
    return value


def _non_negative_finite_amount(raw: object) -> Decimal:
    if not isinstance(raw, str) or not raw.strip():
        raise DevelopmentError("invalid_pricing_preflight")
    value = Decimal(raw)
    if not value.is_finite() or value < 0:
        raise DevelopmentError("invalid_pricing_preflight")
    return value