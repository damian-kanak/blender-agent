"""Read-only world-space mesh measurements and broad-phase overlap checks."""
import json
import math
from dataclasses import dataclass

from blender_agent.blender.observation import checked_text

MARKER = "BLENDER_AGENT_GEOMETRY:"
AXES = ("X", "Y", "Z")
MAX_VERTICES = 1_000_000
OVERLAP_EPSILON_M = 1e-6

# Executed inside Blender. No bpy.ops, writes or selection changes.
# Read evaluated mesh vertices rather than local object.dimensions.
GEOMETRY_CODE = """import bpy
import json

target_name = TARGET_LITERAL
scene = bpy.context.scene
view_layer = bpy.context.view_layer
depsgraph = bpy.context.evaluated_depsgraph_get()
target = view_layer.objects.get(target_name)
if target is None or target.type != "MESH":
    raise ValueError("Target is missing or not a mesh in the active view layer: " + target_name)

def measure(obj, vertex_budget):
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.data
    vertices = mesh.vertices
    count = len(vertices)
    if count > vertex_budget:
        raise ValueError("Vertex scan limit exceeded")
    if count == 0:
        return None
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for vertex in vertices:
        point = evaluated.matrix_world @ vertex.co
        for axis in range(3):
            lo[axis] = min(lo[axis], float(point[axis]))
            hi[axis] = max(hi[axis], float(point[axis]))
    return {
        "name": obj.name,
        "min": lo,
        "max": hi,
        "vertices": count,
        "faces": len(mesh.polygons),
    }

measured = []
empty_meshes = []
remaining = VERTEX_BUDGET
for obj in view_layer.objects:
    if obj.type != "MESH":
        continue
    row = measure(obj, remaining)
    if row is None:
        empty_meshes.append(obj.name)
        continue
    remaining -= row["vertices"]
    measured.append(row)

print("BLENDER_AGENT_GEOMETRY:" + json.dumps({
    "scene": scene.name,
    "view_layer": view_layer.name,
    "frame": scene.frame_current,
    "unit_system": scene.unit_settings.system,
    "unit_scale": scene.unit_settings.scale_length,
    "meshes": measured,
    "empty_meshes": empty_meshes,
}, allow_nan=False))
"""


@dataclass(frozen=True)
class Bounds:
    name: str
    minimum: tuple[float, float, float]
    maximum: tuple[float, float, float]
    vertices: int
    faces: int

    @property
    def extents(self):
        return tuple(hi - lo for lo, hi in zip(self.minimum, self.maximum))

    @property
    def center(self):
        return tuple((lo + hi) / 2 for lo, hi in zip(self.minimum, self.maximum))


@dataclass(frozen=True)
class TyreSpec:
    # Experiment 12's torus is upright, with axle along Y.
    extents_m: tuple[float, float, float] = (0.60, 0.12, 0.60)
    center_m: tuple[float, float, float] = (2.0, 0.0, 0.30)
    tolerance_m: float = 0.002


def build_geometry_code(target: str) -> str:
    if not isinstance(target, str) or not target.strip():
        raise ValueError("An exact target name is required")
    return (GEOMETRY_CODE.replace("VERTEX_BUDGET", str(MAX_VERTICES))
            .replace("TARGET_LITERAL", repr(target)))


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Expected a finite number")
    return float(value)


def _vector(values):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError("Expected a three-component vector")
    return tuple(_number(v) for v in values)


def _bounds(row, scale):
    name = row["name"]
    if not isinstance(name, str) or not name:
        raise ValueError("Invalid object name")
    minimum = tuple(_number(v * scale) for v in _vector(row["min"]))
    maximum = tuple(_number(v * scale) for v in _vector(row["max"]))
    if any(lo > hi for lo, hi in zip(minimum, maximum)):
        raise ValueError("Invalid bounding box")
    vertices, faces = row["vertices"], row["faces"]
    if type(vertices) is not int or vertices <= 0 or type(faces) is not int or faces < 0:
        raise ValueError("Invalid mesh counts")
    return Bounds(name, minimum, maximum, vertices, faces)


def overlap_extents(a: Bounds, b: Bounds):
    """World AABB intersection widths, not mesh intersection."""
    return tuple(max(0.0, min(ahi, bhi) - max(alo, blo))
                 for alo, ahi, blo, bhi in zip(
                     a.minimum, a.maximum, b.minimum, b.maximum))


def _check_vector(expected, actual, tolerance):
    return {
        axis: {"expected_m": e, "actual_m": a, "error_m": a - e,
               "passed": abs(a - e) <= tolerance + 1e-12}
        for axis, e, a in zip(AXES, expected, actual)
    }


def evaluate(payload: dict, target: str, spec: TyreSpec = TyreSpec()) -> dict:
    """Convert Blender units, verify the fixture and preview overlap candidates."""
    expected_extents = _vector(spec.extents_m)
    expected_center = _vector(spec.center_m)
    tolerance = _number(spec.tolerance_m)
    if tolerance < 0 or any(v <= 0 for v in expected_extents):
        raise ValueError("Invalid specification")

    system = payload["unit_system"]
    if system not in ("NONE", "METRIC", "IMPERIAL"):
        raise ValueError("Unknown Blender unit system")
    raw_scale = _number(payload["unit_scale"])
    if raw_scale <= 0:
        raise ValueError("Invalid unit scale")
    # Unitless scenes require an explicit convention; matches Experiment 12.
    scale = 1.0 if system == "NONE" else raw_scale

    rows = payload["meshes"]
    if not isinstance(rows, list):
        raise ValueError("Invalid mesh inventory")
    meshes = {}
    for row in rows:
        bounds = _bounds(row, scale)
        if bounds.name in meshes:
            raise ValueError("Duplicate mesh name")
        meshes[bounds.name] = bounds
    empty = payload["empty_meshes"]
    if (not isinstance(empty, list) or
        not all(isinstance(name, str) and name for name in empty) or
        len(set(empty)) != len(empty) or set(empty) & meshes.keys()):
        raise ValueError("Invalid empty mesh inventory")
    if target not in meshes:
        raise ValueError("Target has no measured mesh vertices")

    measured = meshes[target]
    extent_checks = _check_vector(expected_extents, measured.extents, tolerance)
    center_checks = _check_vector(expected_center, measured.center, tolerance)
    matches = all(check["passed"] for check in
                  (*extent_checks.values(), *center_checks.values()))
    candidates = []
    for name, other in sorted(meshes.items()):
        if name == target:
            continue
        extents = overlap_extents(measured, other)
        if all(value > OVERLAP_EPSILON_M for value in extents):
            candidates.append({"name": name, "aabb_overlap_extents_m": extents})

    scene, layer, frame = payload["scene"], payload["view_layer"], payload["frame"]
    if not isinstance(scene, str) or not isinstance(layer, str) or type(frame) is not int:
        raise ValueError("Invalid scene metadata")

    return {
        "target": target,
        "scene": scene,
        "view_layer": layer,
        "frame": frame,
        "unit_system": system,
        "scene_unit_scale": raw_scale,
        "metres_per_blender_unit": scale,
        "unit_assumption": "1 Blender unit = 1 m" if system == "NONE" else None,
        "world_bounds_m": {"min": measured.minimum, "max": measured.maximum},
        "world_extents_m": dict(zip(AXES, measured.extents)),
        "bounds_center_m": dict(zip(AXES, measured.center)),
        "evaluated_vertices": measured.vertices,
        "evaluated_faces": measured.faces,
        "tolerance_m": tolerance,
        "extent_checks": extent_checks,
        "center_checks": center_checks,
        "spec_matches": matches,
        "aabb_overlap_status": "candidates_need_review" if candidates else "none_detected",
        "aabb_overlap_candidates": candidates,
        "measured_mesh_count": len(meshes),
        "empty_meshes": empty,
        "mesh_intersection_status": "not_assessed",
        "scope": "Evaluated mesh vertices in the active view layer, current frame; "
                 "instances and non-mesh objects are not assessed.",
        "llm_calls": 0,
    }


async def inspect_geometry(session, target: str, spec: TyreSpec = TyreSpec()) -> dict:
    response = await session.call_tool(
        "execute_blender_code", arguments={"code": build_geometry_code(target)}
    )
    message = checked_text(response)
    raw = next((line.split(MARKER, 1)[1] for line in message.splitlines()
                if MARKER in line), None)
    if raw is None:
        raise RuntimeError("Missing geometry marker in Blender response")
    try:
        return evaluate(json.loads(raw), target, spec)
    except (ValueError, TypeError, KeyError, OverflowError, AttributeError) as error:
        raise RuntimeError(f"Invalid geometry evidence: {error}") from error
