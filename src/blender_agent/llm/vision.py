"""Bounded one-image review requests using the existing persistent ledger."""
import base64
import json
import struct
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import BudgetExceeded, ModelPricing

# Standard GPT-5.4 mini rates, checked 2026-12-29.
# https://developers.openai.com/api/docs/models/gpt-5.4-mini
# https://developers.openai.com/api/docs/guides/images-vision
MODEL = "gpt-5.4-mini"
PRICING = ModelPricing(Decimal("0.75"), Decimal("4.50"))
MAX_OUTPUT_TOKENS = 1200
MAX_REQUEST_USD = Decimal("0.02")
# High detail: up to 2500 patches x 1.2; allow for rounding.
IMAGE_TOKEN_ALLOWANCE = 3001
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "verdict": {
            "type": "string",
            "enum": ["looks_consistent", "issues_detected", "uncertain"],
        },
        "findings": {"type": "array", "items": {"type": "string"}},
        "requested_checks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["verdict", "findings", "requested_checks"],
}


@dataclass(frozen=True)
class ImageInput:
    data: bytes

    def __post_init__(self):
        # This experiment only accepts one PNG angle sheet, not arbitrary URLs.
        if (
            not isinstance(self.data, bytes)
            or not 24 <= len(self.data) <= 4 * 1024 * 1024
            or self.data[:8] != b"\x89PNG\r\n\x1a\n"
            or self.data[8:16] != b"\x00\x00\x00\x0dIHDR"
        ):
            raise ValueError("Expected a PNG with IHDR, at most 4 MiB")
        width, height = self.size
        if not (1 <= width <= 1100 and 1 <= height <= 1100):
            raise ValueError("Preview dimensions exceed the 1100px experiment limit")

    @property
    def size(self):
        return struct.unpack(">II", self.data[16:24])

    @classmethod
    def from_path(cls, path: Path):
        with path.open("rb") as stream:
            return cls(stream.read(4 * 1024 * 1024 + 1))

    @property
    def data_url(self):
        return "data:image/png;base64," + base64.b64encode(self.data).decode("ascii")


@dataclass(frozen=True)
class VisionResponse:
    text: str
    input_tokens: int
    output_tokens: int
    status: str = "completed"


class VisionProvider(Protocol):
    model: str

    async def generate(
        self, prompt: str, image: ImageInput, max_output_tokens: int
    ) -> VisionResponse:
        ...


@dataclass(frozen=True)
class VisionEstimate:
    text_tokens: int
    image_tokens: int
    max_output_tokens: int
    reserved_usd: Decimal


def estimate(prompt: str) -> VisionEstimate:
    """Conservative local allowance, not an API billing guarantee."""
    if not prompt.strip() or len(prompt.encode("utf-8")) > 8192:
        raise ValueError("Prompt must contain 1 to 8192 UTF-8 bytes")
    # Every byte is an intentionally generous text-token estimate. Include
    # schema bytes and an allowance for API framing / hidden overhead.
    text_tokens = len(prompt.encode("utf-8")) + len(
        json.dumps(REVIEW_SCHEMA).encode("utf-8")
    ) + 1024
    cost = PRICING.calculate(text_tokens + IMAGE_TOKEN_ALLOWANCE, MAX_OUTPUT_TOKENS)
    # 20% reserve cushion. Round upward to the ledger's nano-dollar precision.
    from decimal import ROUND_CEILING
    reserved = (cost * Decimal("1.20")).quantize(
        Decimal("0.000000001"), rounding=ROUND_CEILING
    )
    return VisionEstimate(text_tokens, IMAGE_TOKEN_ALLOWANCE, MAX_OUTPUT_TOKENS, reserved)


class VisionGateway:
    """Separate vision path; same ledger and global spending limit as modeller."""

    def __init__(self, provider: VisionProvider, ledger: SpendingLedger, limit: Decimal):
        if provider.model != MODEL:
            raise ValueError("Unsupported vision model/pricing profile")
        self.provider = provider
        self.ledger = ledger
        self.limit = limit

    async def generate(self, prompt: str, image: ImageInput) -> VisionResponse:
        plan = estimate(prompt)
        if plan.reserved_usd > MAX_REQUEST_USD:
            raise BudgetExceeded("Per-review reservation exceeds $0.02")
        request_id = self.ledger.reserve(
            agent="reviewer", model=MODEL, cost=plan.reserved_usd,
            usable_limit=self.limit,
        )
        # Uncertain failures intentionally retain the reservation for reconciliation.
        response = await self.provider.generate(prompt, image, MAX_OUTPUT_TOKENS)
        if any(type(n) is not int or n < 0 for n in (
            response.input_tokens, response.output_tokens
        )):
            raise RuntimeError("Invalid usage; reservation retained")
        actual = PRICING.calculate(response.input_tokens, response.output_tokens)
        self.ledger.settle(request_id, actual)
        if actual > plan.reserved_usd or response.output_tokens > MAX_OUTPUT_TOKENS:
            raise BudgetExceeded("Reported usage exceeded reservation or output cap; inspect ledger")
        if response.status != "completed":
            raise RuntimeError("Visual response incomplete; usage settled, no automatic retry")
        return response
