"""Experiment 16. Measurements for fixed, indexed wheel profiles in world metres."""
import json
import math
from textwrap import indent

from blender_agent.blender.experimental_tyre import CHECK, SECTIONS, Dimensions, TyreScene
from blender_agent.blender.geometry import TyreSpec, evaluate
from blender_agent.blender.observation import checked_text

FIT_TOLERANCE = 0.001
ANGLE_TOLERANCE_DEG = 0.5


class RimDimensions(Dimensions):
    diameter_range = (0.30, 0.42)
    width_range = (0.06, 0.11)


class WheelPart(TyreScene):
    def __init__(self, session, scene_id, inventory, kind):
        super().__init__(session)
        self.scene_id = scene_id
        self.simulated_inventory = inventory
        self.kind = kind
        self.target = f"Experiment16_{kind}_{self.owner[:12]}"

    async def inventory(self):
        if self.session is None:
            return self.simulated_inventory.copy()
        return await super().inventory()

    async def apply(self, dimensions):
        await super().apply(dimensions)
        if self.session is None:
            self.simulated_inventory[self.target] = "MESH"

    def simulated_points(self):
        # Same indexed cross-section as the Blender mesh, scaled by the proposal.
        diameter, width, _ = self.spec.extents_m
        radial = self.dimensions.diameter_m / diameter
        axial = self.dimensions.width_m / width
        x, y, z = self.spec.center_m
        return [(x + r * radial * math.cos(math.tau * i / SECTIONS), y + offset * axial,
                 z + r * radial * math.sin(math.tau * i / SECTIONS))
                for i in range(SECTIONS) for r, offset in self.profile]


class RimScene(WheelPart):
    spec = TyreSpec(extents_m=(0.36, 0.09, 0.36))
    dimension_type = RimDimensions
    initial_proposal = RimDimensions(0.34, 0.09)
    # Outer left/right, then inner right/left. The bore is 320 mm.
    profile = ((0.18, -0.045), (0.18, 0.045), (0.16, 0.045), (0.16, -0.045))


async def assembly_points(parts):
    """Sample both evaluated objects together, rechecking ownership before reading."""
    tyre, rim = parts
    if tyre.session is None:
        return [part.simulated_points() for part in parts]
    targets = [(p.target, p.owner, p.identity, SECTIONS * len(p.profile)) for p in parts]
    code = f"""import bpy, json, math
scene = bpy.context.scene
units = scene.unit_settings
unit = 1.0 if units.system == "NONE" else units.scale_length
if not math.isfinite(unit) or unit <= 0:
    raise ValueError("Invalid units")
if set(scene.objects.keys()) != set([{tyre.target!r}, {rim.target!r}]):
    raise ValueError("Unexpected assembly inventory")
depsgraph = bpy.context.evaluated_depsgraph_get()
def points(name, owner, expected, count):
{indent(CHECK, '    ')}
    evaluated = obj.evaluated_get(depsgraph)
    if len(evaluated.data.vertices) != count or len(evaluated.data.polygons) != count:
        raise ValueError("Unexpected wheel mesh counts")
    return [[float(c) * unit for c in evaluated.matrix_world @ v.co]
            for v in evaluated.data.vertices]
print("WHEEL_POINTS:" + json.dumps([points(*row) for row in {targets!r}], allow_nan=False))
"""
    result = await tyre.session.call_tool("execute_blender_code", arguments={"code": code})
    message = checked_text(result)
    if "WHEEL_POINTS:" not in message:
        raise RuntimeError("Missing wheel measurements")
    return json.loads(message.rsplit("WHEEL_POINTS:", 1)[1])


def _angle(axis, other):
    dot = sum(a*b for a, b in zip(axis, other))
    return math.degrees(math.acos(max(-1.0, min(1.0, dot))))


def _measure(part, points):
    stride = len(part.profile)
    if len(points) != SECTIONS * stride or any(
        len(p) != 3 or any(type(c) not in (float, int) or not math.isfinite(c) for c in p)
        for p in points
    ):
        raise ValueError("Incomplete or invalid wheel samples")
    axes = list(zip(*points))
    bounds = evaluate({
        "scene": "Assembly sample", "view_layer": "World", "frame": 0,
        "unit_system": "METRIC", "unit_scale": 1, "empty_meshes": [],
        "meshes": [{"name": part.target, "min": [min(a) for a in axes],
                    "max": [max(a) for a in axes], "vertices": len(points), "faces": len(points)}],
    }, part.target, part.spec)
    centre = [bounds["bounds_center_m"][axis] for axis in "XYZ"]
    # Each section contains both axial extremes at the same local radius.
    high = max(range(stride), key=lambda j: part.profile[j][1])
    low = min(range(stride), key=lambda j: part.profile[j][1])
    vectors = [[a-b for a, b in zip(points[i+high], points[i+low])]
               for i in range(0, len(points), stride)]
    mean = [sum(axis) / SECTIONS for axis in zip(*vectors)]
    length = math.hypot(*mean)
    if length < 1e-9:
        raise ValueError("Degenerate axle")
    axis = [c / length for c in mean]
    radii = [math.hypot(x-centre[0], z-centre[2]) for x, _, z in points]
    # Inspect every radial and axial sample, including the tyre opening and rim bore.
    profile_error = max(
        max(abs(radius - part.profile[i % stride][0]),
            abs(p[1] - centre[1] - part.profile[i % stride][1]))
        for i, (radius, p) in enumerate(zip(radii, points))
    )
    return {"passed": bounds["spec_matches"] and profile_error <= FIT_TOLERANCE,
            "center_m": centre, "axis": axis, "axis_error_deg": _angle(axis, [0, 1, 0]),
            "outer_diameter_m": 2 * max(radii), "inner_diameter_m": 2 * min(radii),
            "width_m": bounds["world_extents_m"]["Y"], "profile_error_m": profile_error,
            "bounds_passed": bounds["spec_matches"]}


def verify_fit(parts, samples):
    if len(samples) != 2:
        raise ValueError("Expected two wheel components")
    tyre, rim = [_measure(part, points) for part, points in zip(parts, samples)]
    t, r = tyre["center_m"], rim["center_m"]
    offset = math.hypot(t[0]-r[0], t[2]-r[2])
    axial = abs(t[1]-r[1])
    tilt = _angle(tyre["axis"], rim["axis"])
    margin = (tyre["width_m"] - rim["width_m"]) / 2 - axial
    # Match the two edges of the rim barrel to the corresponding tyre seat
    # at each indexed angle. Both profiles use the same angular origin.
    tyre_stride, rim_stride = (len(part.profile) for part in parts)
    seat_index = min(range(tyre_stride), key=lambda j: parts[0].profile[j][0])
    seats = samples[0][seat_index::tyre_stride]
    distances = []
    for i, seat in enumerate(seats):
        for edge in samples[1][rim_stride*i:rim_stride*i+2]:
            distances.append(math.hypot(seat[0]-edge[0], seat[2]-edge[2]))
    checks = {
        "component_bounds": tyre["bounds_passed"] and rim["bounds_passed"],
        "profiles": max(tyre["profile_error_m"], rim["profile_error_m"]) <= FIT_TOLERANCE,
        "axle_alignment": max(tilt, tyre["axis_error_deg"], rim["axis_error_deg"]) <= ANGLE_TOLERANCE_DEG,
        "concentricity": offset <= FIT_TOLERANCE,
        "axial_centring": axial <= FIT_TOLERANCE,
        "radial_fit": max(distances) <= FIT_TOLERANCE,
        "axial_fit": margin >= 0,
    }
    return {"passed": all(checks.values()), "checks": checks, "tyre": tyre, "rim": rim,
            "axis_angle_deg": tilt, "radial_offset_m": offset, "axial_offset_m": axial,
            "min_side_margin_m": margin, "max_seat_mismatch_m": max(distances),
            "sections": SECTIONS, "fit_tolerance_m": FIT_TOLERANCE,
            "angle_tolerance_deg": ANGLE_TOLERANCE_DEG}
