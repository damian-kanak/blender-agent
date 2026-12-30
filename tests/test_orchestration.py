"""Exercise the actual workflow helpers against an in-memory MCP transport."""
import base64
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from blender_agent.blender.orchestration import run_fixture_workflow


def result(text, image=None, error=False):
    content = [SimpleNamespace(type="text", text=text)]
    if image is not None:
        content.append(SimpleNamespace(type="image", mime_type="image/png",
                                       data=base64.b64encode(image).decode()))
    return SimpleNamespace(content=content, is_error=error)


class FakeSession:
    def __init__(self, fault=None):
        self.fault = fault
        self.target = None
        self.calls = []

    async def call_tool(self, name, arguments):
        code = arguments.get("code", "")
        if name == "look":
            self.calls.append("capture")
            assert arguments["target"] == [self.target]
            if self.fault == "capture":
                return result("plain viewport")
            return result("Targeted angles", b"\x89PNG\r\n\x1a\n" if self.fault != "header" else b"bad")
        if "FIXTURE_CREATED:" in code:
            self.calls.append("create")
            self.target = re.search(r"PerceptionTyre_[0-9a-f]{12}", code).group()
            return result("FIXTURE_CREATED:" + self.target)
        if "BLENDER_AGENT_SNAPSHOT:" in code:
            self.calls.append("snapshot")
            if self.fault == "preflight":
                return result("Error: not connected", error=True)
            rows = [{"name": "Camera", "type": "CAMERA"}]
            if self.target:
                rows.append({"name": self.target, "type": "MESH"})
                if self.fault == "inventory":
                    rows.append({"name": "unexpected", "type": "MESH"})
            return result("BLENDER_AGENT_SNAPSHOT:" + json.dumps(rows))
        if "BLENDER_AGENT_GEOMETRY:" in code:
            self.calls.append("geometry")
            if self.fault == "geometry_error":
                return result("Error: missing target", error=True)
            return result("BLENDER_AGENT_GEOMETRY:" + json.dumps({
                "scene": "Scene", "view_layer": "ViewLayer", "frame": 1,
                "unit_system": "METRIC", "unit_scale": 1.0,
                "empty_meshes": [],
                "meshes": [{"name": self.target, "min": [1.7, -0.06, 0],
                            "max": [2.3, 0.06, 0.7 if self.fault == "size" else 0.6],
                            "vertices": 576, "faces": 576}],
            }))
        raise AssertionError("Unexpected MCP call")


class TestOrchestration(unittest.IsolatedAsyncioTestCase):
    async def run_case(self, fault=None):
        session = FakeSession(fault)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run"
            report = await run_fixture_workflow(session, path)
            saved = json.loads((path / "report.json").read_text())
            self.assertEqual(saved, json.loads(json.dumps(report)))
            files = {p.name for p in path.iterdir()}
        return report, session.calls, files

    async def test_happy_path(self):
        report, calls, files = await self.run_case()
        self.assertEqual(calls, ["snapshot", "create", "snapshot", "geometry", "capture"])
        self.assertEqual(report["status"], "needs_visual_review")
        self.assertTrue(report["geometry"]["spec_matches"])
        self.assertTrue(report["review"]["inventory_passed"])
        self.assertEqual(report["review"]["visual_status"], "not_assessed")
        self.assertEqual(report["llm_calls"], 0)
        self.assertEqual(report["api_cost_usd"], "0.00")
        self.assertEqual(files, {"before.json", "after.json", "delta.json", "geometry.json",
                                 "angles_0.png", "caption.txt", "report.json"})

    async def test_preflight_stops_without_mutation(self):
        report, calls, _ = await self.run_case("preflight")
        self.assertEqual(calls, ["snapshot"])
        self.assertEqual(report["status"], "failed")
        self.assertFalse(report["fixture_may_remain"])

    async def test_inventory_gate(self):
        report, calls, _ = await self.run_case("inventory")
        self.assertEqual(calls, ["snapshot", "create", "snapshot"])
        self.assertEqual(report["status"], "rejected")

    async def test_size_gate(self):
        report, calls, files = await self.run_case("size")
        self.assertEqual(calls[-1], "geometry")
        self.assertEqual(report["status"], "rejected")
        self.assertIn("geometry.json", files)
        self.assertNotIn("angles_0.png", files)

    async def test_geometry_error(self):
        report, calls, _ = await self.run_case("geometry_error")
        self.assertEqual(calls[-1], "geometry")
        self.assertEqual(report["status"], "failed")
        self.assertTrue(report["fixture_may_remain"])

    async def test_capture_fallback(self):
        report, _, files = await self.run_case("capture")
        self.assertEqual(report["stage"], "capture")
        self.assertEqual(report["status"], "failed")
        self.assertNotIn("angles_0.png", files)

    async def test_invalid_image_header(self):
        report, _, _ = await self.run_case("header")
        self.assertEqual(report["stage"], "review")
        self.assertEqual(report["status"], "failed")

    async def test_existing_run_directory_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            session = FakeSession()
            with self.assertRaises(FileExistsError):
                await run_fixture_workflow(session, Path(directory))
            self.assertEqual(session.calls, [])
