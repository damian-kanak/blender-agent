import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from blender_agent.blender.observation import (
    capture_target,
    scene_delta,
    snapshot,
)


def result(*items, is_error=False):
    return SimpleNamespace(content=items, is_error=is_error)


def text(value):
    return SimpleNamespace(type="text", text=value)


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return self.response


class ObservationTests(unittest.TestCase):
    def test_snapshot_reads_inventory(self):
        payload = json.dumps([{"name": "Tyre", "type": "MESH"}])
        session = FakeSession(result(text("Code executed successfully: BLENDER_AGENT_SNAPSHOT:" + payload)))
        self.assertEqual(asyncio.run(snapshot(session)), {"Tyre": "MESH"})

    def test_snapshot_missing_marker_fails(self):
        session = FakeSession(result(text("Code executed successfully")))
        with self.assertRaisesRegex(RuntimeError, "Missing snapshot"):
            asyncio.run(snapshot(session))

    def test_snapshot_rejects_safe_mode_error(self):
        session = FakeSession(result(text("Rejected by safe mode")))
        with self.assertRaises(RuntimeError):
            asyncio.run(snapshot(session))

    def test_delta_reports_add_remove_and_type_change(self):
        before = {"Cube": "MESH", "Old": "MESH"}
        after = {"Cube": "EMPTY", "Tyre": "MESH"}
        self.assertEqual(scene_delta(before, after), {
            "added": ["Tyre"], "removed": ["Old"], "type_changed": ["Cube"]
        })

    def test_capture_targets_and_saves_image(self):
        image = SimpleNamespace(
            type="image", mime_type="image/png",
            data=base64.b64encode(b"test-image").decode(),
        )
        session = FakeSession(result(image, text("Angles")))
        with tempfile.TemporaryDirectory() as directory:
            paths = asyncio.run(capture_target(session, ["Tyre"], Path(directory)))
            self.assertEqual(paths[0].read_bytes(), b"test-image")
            self.assertEqual(session.calls[0][1]["target"], ["Tyre"])
            self.assertEqual(session.calls[0][1]["mode"], "angles")
            with self.assertRaises(FileExistsError):
                asyncio.run(capture_target(session, ["Tyre"], Path(directory)))

    def test_capture_rejects_fallback_even_with_image(self):
        image = SimpleNamespace(type="image", mime_type="image/png", data="dGVzdA==")
        session = FakeSession(result(image, text("so this is the plain viewport.")))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "fell back"):
                asyncio.run(capture_target(session, ["Tyre"], Path(directory)))
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_capture_rejects_no_image(self):
        session = FakeSession(result(text("No image available")))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, "no preview"):
                asyncio.run(capture_target(session, ["Tyre"], Path(directory)))

    def test_capture_rejects_tool_error(self):
        session = FakeSession(result(text("Failed"), is_error=True))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                asyncio.run(capture_target(session, ["Tyre"], Path(directory)))
