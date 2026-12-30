import asyncio
import json
import struct
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from blender_agent.agents.visual_reviewer import VisualReviewer, parse_report
from blender_agent.budget.ledger import SpendingLedger
from blender_agent.budget.pricing import BudgetExceeded
from blender_agent.llm.vision import (
    MODEL, MAX_OUTPUT_TOKENS, ImageInput, VisionGateway, VisionResponse, estimate,
)
from blender_agent.llm.vision_provider import OpenAIVisionProvider


def image(width=1028, height=1028):
    # Header fixture only; deliberately not a decodable PNG.
    return ImageInput(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + struct.pack(">II", width, height))


class Provider:
    model = MODEL

    def __init__(self, response=None):
        self.calls = 0
        self.response = response or VisionResponse(
            '{"verdict":"uncertain","findings":[],"requested_checks":[]}', 1800, 100
        )

    async def generate(self, prompt, image, max_output_tokens):
        self.calls += 1
        self.image = image
        self.cap = max_output_tokens
        return self.response


class VisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = SpendingLedger(Path(tmp.name) / "test.db")
        self.prompt = "Review this tyre"
        self.image = image()

    def test_estimate_includes_image_and_output(self):
        plan = estimate(self.prompt)
        self.assertEqual(plan.image_tokens, 3001)
        self.assertEqual(plan.max_output_tokens, MAX_OUTPUT_TOKENS)
        self.assertGreater(plan.reserved_usd, Decimal("0.0054"))

    def test_budget_blocked_before_provider(self):
        p = Provider()
        gateway = VisionGateway(p, self.ledger, Decimal("0.0001"))
        with self.assertRaises(BudgetExceeded):
            asyncio.run(gateway.generate(self.prompt, self.image))
        self.assertEqual(p.calls, 0)

    def test_shared_budget_with_modeller(self):
        tx = self.ledger.reserve("modeller", "other-model", Decimal("0.085"), Decimal("0.09"))
        self.ledger.settle(tx, Decimal("0.085"))
        p = Provider()
        with self.assertRaises(BudgetExceeded):
            asyncio.run(VisionGateway(p, self.ledger, Decimal("0.09")).generate(self.prompt, self.image))
        self.assertEqual(p.calls, 0)

    def test_actual_cost_settled_and_image_handoff(self):
        p = Provider()
        report, _usage = asyncio.run(
            VisualReviewer(VisionGateway(p, self.ledger, Decimal("0.09")))
            .review(self.prompt, self.image),
        )
        self.assertEqual(report.verdict, "uncertain")
        self.assertEqual(p.image, self.image)
        self.assertEqual(p.cap, MAX_OUTPUT_TOKENS)
        self.assertEqual(self.ledger.totals(), {"spent": Decimal("0.0018"), "reserved": Decimal("0")})

    def test_invalid_json_still_charged(self):
        p = Provider(VisionResponse("bad json", 1800, 100))
        with self.assertRaises(ValueError):
            asyncio.run(
                VisualReviewer(VisionGateway(p, self.ledger, Decimal("0.09")))
                .review(self.prompt, self.image),
            )
        self.assertEqual(self.ledger.totals()["spent"], Decimal("0.0018"))

    def test_incomplete_response_settled(self):
        p = Provider(VisionResponse("", 1800, 100, "incomplete"))
        with self.assertRaises(RuntimeError):
            asyncio.run(VisionGateway(p, self.ledger, Decimal("0.09")).generate(self.prompt, self.image))
        self.assertEqual(self.ledger.totals()["spent"], Decimal("0.0018"))
        self.assertEqual(p.calls, 1)

    def test_uncertain_failure_retains_reservation(self):
        p = Provider()
        p.generate = AsyncMock(side_effect=TimeoutError)
        with self.assertRaises(TimeoutError):
            asyncio.run(VisionGateway(p, self.ledger, Decimal("0.09")).generate(self.prompt, self.image))
        self.assertEqual(self.ledger.totals()["reserved"], estimate(self.prompt).reserved_usd)

    def test_overrun_charged_and_stopped(self):
        p = Provider(VisionResponse("{}", 100000, 100))
        with self.assertRaises(BudgetExceeded):
            asyncio.run(VisionGateway(p, self.ledger, Decimal("0.09")).generate(self.prompt, self.image))
        self.assertEqual(self.ledger.totals()["spent"], Decimal("0.07545"))

    def test_oversized_image_rejected(self):
        with self.assertRaises(ValueError):
            image(2000, 1028)
        with self.assertRaises(ValueError):
            ImageInput(b"not a PNG")

    def test_invalid_verdict_rejected(self):
        with self.assertRaises(ValueError):
            parse_report(json.dumps({"verdict":"approved", "findings":[], "requested_checks":[]}))

    def test_sdk_payload_without_network(self):
        create = AsyncMock(return_value=SimpleNamespace(
            output_text="{}", status="completed",
            usage=SimpleNamespace(input_tokens=1800, output_tokens=100),
        ))
        client = SimpleNamespace(responses=SimpleNamespace(create=create))
        p = OpenAIVisionProvider("not-a-real-key", client=client)
        response = asyncio.run(p.generate(self.prompt, self.image, MAX_OUTPUT_TOKENS))
        args = create.call_args.kwargs
        self.assertEqual(args["model"], MODEL)
        self.assertEqual(args["input"][0]["content"][1]["image_url"], self.image.data_url)
        self.assertEqual(args["input"][0]["content"][1]["detail"], "high")
        self.assertTrue(args["text"]["format"]["strict"])
        self.assertFalse(args["store"])
        self.assertEqual(args["service_tier"], "default")
        self.assertEqual(response.input_tokens, 1800)
