import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from blender_agent.agents.reviewer import (
    MockReviewProvider,
    ReviewerAgent,
    load_review_request,
)
from blender_agent.blender.observation import scene_delta


class ReviewerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.run_dir = Path(self.temp.name)
        self.target = "PerceptionTyre_test"
        self.instruction = "Create one tyre mesh."
        self.before = {"Cube": "MESH"}
        self.after = {"Cube": "MESH", self.target: "MESH"}
        self.write_snapshots()
        # The loader verifies only file headers; this is deliberately not a full PNG.
        (self.run_dir / "angles_0.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (self.run_dir / "caption.txt").write_text("Four target angles")

    def write_snapshots(self):
        for name, data in (
            ("before", self.before),
            ("after", self.after),
            ("delta", scene_delta(self.before, self.after)),
        ):
            (self.run_dir / f"{name}.json").write_text(json.dumps(data))

    def load(self):
        return load_review_request(self.run_dir, self.target, self.instruction)

    def review(self):
        agent = ReviewerAgent(MockReviewProvider())
        return asyncio.run(agent.review_run(
            self.run_dir, self.target, self.instruction
        ))

    def test_success_requires_visual_review(self):
        report = self.review()
        self.assertTrue(report.inventory_passed)
        self.assertEqual(report.verdict, "needs_visual_review")
        self.assertEqual(report.visual_status, "not_assessed")

    def test_rejects_removed_objects(self):
        del self.after["Cube"]
        self.write_snapshots()
        self.assertEqual(self.review().verdict, "rejected")

    def test_rejects_extra_addition(self):
        self.after["Unexpected"] = "MESH"
        self.write_snapshots()
        self.assertEqual(self.review().verdict, "rejected")

    def test_rejects_changed_type(self):
        self.after["Cube"] = "EMPTY"
        self.write_snapshots()
        self.assertEqual(self.review().verdict, "rejected")

    def test_rejects_wrong_target_type(self):
        self.after[self.target] = "EMPTY"
        self.write_snapshots()
        self.assertEqual(self.review().verdict, "rejected")

    def test_rejects_missing_target(self):
        del self.after[self.target]
        self.write_snapshots()
        self.assertEqual(self.review().verdict, "rejected")

    def test_rejects_inconsistent_delta(self):
        (self.run_dir / "delta.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.load()

    def test_rejects_missing_preview(self):
        (self.run_dir / "angles_0.png").unlink()
        with self.assertRaisesRegex(ValueError, "preview"):
            self.load()

    def test_rejects_invalid_image_header(self):
        (self.run_dir / "angles_0.png").write_bytes(b"not an image")
        with self.assertRaisesRegex(ValueError, "preview"):
            self.load()

    def test_rejects_viewport_fallback(self):
        (self.run_dir / "caption.txt").write_text("so this is the plain viewport")
        with self.assertRaisesRegex(ValueError, "fallback"):
            self.load()

    def test_provider_receives_handoff(self):
        class RecordingProvider:
            async def review(self, request):
                self.request = request
                return await MockReviewProvider().review(request)

        provider = RecordingProvider()
        agent = ReviewerAgent(provider)
        asyncio.run(agent.review_run(self.run_dir, self.target, self.instruction))
        self.assertEqual(provider.request.target, self.target)
        self.assertEqual(provider.request.instruction, self.instruction)
        self.assertEqual(provider.request.images, (self.run_dir / "angles_0.png",))
