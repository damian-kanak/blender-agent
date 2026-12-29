import asyncio
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

from blender_agent.blender.geometry import (
    MARKER, TyreSpec, build_geometry_code, evaluate, inspect_geometry,
)


def row(name, lo, hi):
    return {"name": name, "min": lo, "max": hi, "vertices": 64, "faces": 64}


def payload(*other):
    return {
        "scene": "Scene", "view_layer": "ViewLayer", "frame": 1,
        "unit_system": "NONE", "unit_scale": 1.0,
        "meshes": [row("Tyre", [1.7, -0.06, 0.0], [2.3, 0.06, 0.6]), *other],
        "empty_meshes": [],
    }


class GeometryTests(unittest.TestCase):
    def test_fixture_matches(self):
        report = evaluate(payload(), "Tyre")
        self.assertTrue(report["spec_matches"])
        self.assertAlmostEqual(report["world_extents_m"]["X"], 0.6)
        self.assertAlmostEqual(report["world_extents_m"]["Y"], 0.12)
        self.assertEqual(report["mesh_intersection_status"], "not_assessed")
        self.assertEqual(report["unit_assumption"], "1 Blender unit = 1 m")

    def test_different_width_fails(self):
        p = payload()
        p["meshes"][0]["max"][1] = 0.1
        self.assertFalse(evaluate(p, "Tyre")["spec_matches"])

    def test_center_mismatch(self):
        p = payload()
        p["meshes"][0]["min"][0] += 1
        p["meshes"][0]["max"][0] += 1
        report = evaluate(p, "Tyre")
        self.assertTrue(report["extent_checks"]["X"]["passed"])
        self.assertFalse(report["center_checks"]["X"]["passed"])

    def test_metric_units_conversion(self):
        p = payload()
        p["unit_system"] = "METRIC"
        p["unit_scale"] = 0.01
        p["meshes"][0]["min"] = [170, -6, 0]
        p["meshes"][0]["max"] = [230, 6, 60]
        self.assertTrue(evaluate(p, "Tyre")["spec_matches"])

    def test_overlap_candidate_does_not_claim_contact(self):
        p = payload(row("Rim", [1.8, -0.04, 0.1], [2.2, 0.04, 0.5]))
        report = evaluate(p, "Tyre")
        self.assertEqual([x["name"] for x in report["aabb_overlap_candidates"]], ["Rim"])
        self.assertEqual(report["mesh_intersection_status"], "not_assessed")
        self.assertTrue(report["spec_matches"])

    def test_disjoint_and_touching_not_positive_overlap(self):
        p = payload(row("Far", [3, 0, 0], [4, 1, 1]),
                    row("Touch", [2.3, -0.06, 0], [3, 0.06, 0.6]))
        self.assertEqual(evaluate(p, "Tyre")["aabb_overlap_candidates"], [])

    def test_missing_target(self):
        with self.assertRaisesRegex(ValueError, "no measured"):
            evaluate(payload(), "Missing")

    def test_nonfinite_bounds(self):
        p = payload()
        p["meshes"][0]["max"][0] = float("nan")
        with self.assertRaises(ValueError):
            evaluate(p, "Tyre")

    def test_negative_tolerance(self):
        with self.assertRaises(ValueError):
            evaluate(payload(), "Tyre", TyreSpec(tolerance_m=-1))

    def test_duplicate_names(self):
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            evaluate(payload(row("Tyre", [0, 0, 0], [1, 1, 1])), "Tyre")

    def test_mcp_request_and_response(self):
        class Session:
            async def call_tool(self, name, arguments):
                self.name = name
                self.code = arguments["code"]
                return SimpleNamespace(is_error=False, content=[
                    SimpleNamespace(type="text", text="Code executed successfully: " +
                                    MARKER + json.dumps(payload()))
                ])
        session = Session()
        report = asyncio.run(inspect_geometry(session, "Tyre"))
        self.assertTrue(report["spec_matches"])
        self.assertEqual(session.name, "execute_blender_code")
        self.assertNotIn("bpy.ops", session.code)

    def test_mcp_error_is_not_a_measurement(self):
        class Session:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(is_error=False, content=[
                    SimpleNamespace(type="text", text="Error: target missing")
                ])
        with self.assertRaises(RuntimeError):
            asyncio.run(inspect_geometry(Session(), "Missing"))

    def test_script_reads_world_transformed_vertices(self):
        # Execute the actual script using a deliberately minimal, read-only bpy fake.
        # Matrix maps local (x,y,z) -> world (2+x, -z, .3+y).
        class Matrix:
            def __matmul__(self, point):
                return (2 + point[0], -point[2], .3 + point[1])
        class Objects(list):
            def get(self, name):
                return next((o for o in self if o.name == name), None)
        name = "Tyre'\\name"
        verts = [SimpleNamespace(co=(-.3, -.3, -.06)),
                 SimpleNamespace(co=(.3, .3, .06))]
        evaluated = SimpleNamespace(
            data=SimpleNamespace(vertices=verts, polygons=[1]),
            matrix_world=Matrix(),
        )
        target = SimpleNamespace(name=name, type="MESH",
                                 evaluated_get=lambda graph: evaluated)
        scene = SimpleNamespace(name="Scene", frame_current=1,
                                unit_settings=SimpleNamespace(system="NONE", scale_length=1.0))
        context = SimpleNamespace(scene=scene,
                                  view_layer=SimpleNamespace(name="ViewLayer", objects=Objects([target])),
                                  evaluated_depsgraph_get=lambda: object())
        stdout = io.StringIO()
        with patch.dict(sys.modules, {"bpy": SimpleNamespace(context=context)}), redirect_stdout(stdout):
            exec(compile(build_geometry_code(name), "<geometry>", "exec"), {})
        result = json.loads(stdout.getvalue().split(MARKER, 1)[1])
        self.assertTrue(evaluate(result, name)["spec_matches"])
