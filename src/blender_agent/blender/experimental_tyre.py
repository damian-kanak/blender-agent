"""Trusted profile construction and ownership checks for supervised components."""
from dataclasses import dataclass
import json
import math
from uuid import uuid4

from blender_agent.blender.geometry import TyreSpec, evaluate, inspect_geometry
from blender_agent.blender.observation import checked_text, snapshot


SECTIONS = 48


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate proposal fields")
    return fields


@dataclass(frozen=True)
class Dimensions:
    diameter_m: float
    width_m: float

    diameter_range = (0.45, 0.75)
    width_range = (0.08, 0.16)

    def __post_init__(self):
        for value, (low, high) in ((self.diameter_m, self.diameter_range),
                                   (self.width_m, self.width_range)):
            if type(value) not in (int, float) or not low <= value <= high:
                raise ValueError("Invalid or out-of-range component dimensions")

    @classmethod
    def parse(cls, text):
        data = json.loads(text, object_pairs_hook=unique_fields)
        if not isinstance(data, dict) or set(data) != {"diameter_m", "width_m"}:
            raise ValueError("Expected only diameter_m and width_m")
        return cls(**data)


# Build an upright torus directly in local X/Z with Y as the axle. Using the
# data API avoids changing the active object, selection or existing mesh data.
CREATE = """
if bpy.data.objects.get(name) is not None:
    raise ValueError("Target already exists")
units = scene.unit_settings
unit = 1.0 if units.system == "NONE" else units.scale_length
if not math.isfinite(unit) or unit <= 0:
    raise ValueError("Invalid unit scale")
verts = []
faces = []
steps = len(profile)
for i in range(sections):
    a = math.tau * i / sections
    for j, (radius, y) in enumerate(profile):
        verts.append((radius * math.cos(a) / unit, y / unit, radius * math.sin(a) / unit))
        k = (i + 1) % sections
        n = (j + 1) % steps
        faces.append((i*steps+j, i*steps+n, k*steps+n, k*steps+j))
mesh = bpy.data.meshes.new(name)
mesh.from_pydata(verts, [], faces)
mesh.update()
obj = bpy.data.objects.new(name, mesh)
obj["experiment_15_owner"] = owner
obj.location = (2 / unit, 0, 0.30 / unit)
scene.collection.objects.link(obj)
"""

CHECK = """
obj = scene.objects.get(name)
if (obj is None or obj.type != "MESH" or obj.get("experiment_15_owner") != owner
        or (scene.session_uid, obj.session_uid, obj.data.session_uid) != expected
        or obj.data.users != 1 or obj.parent or obj.children or len(obj.users_scene) != 1
        or obj.library or obj.constraints or obj.modifiers or obj.animation_data):
    raise ValueError("Experimental component ownership or structure changed")
"""


class TyreScene:
    spec = TyreSpec()
    initial_proposal = None
    dimension_type = Dimensions
    profile = tuple((0.24 + 0.06 * math.cos(math.tau * j / 12),
                     0.06 * math.sin(math.tau * j / 12)) for j in range(12))
    scene_id = None

    def __init__(self, session=None):
        self.session = session
        self.owner = uuid4().hex
        self.target = "Experiment15_" + self.owner[:12]
        self.identity = None
        self.dimensions = None

    async def inventory(self):
        if self.session is None:
            return {self.target: "MESH"} if self.dimensions else {}
        return await snapshot(self.session)

    def profile_template_spec(self) -> TyreSpec:
        """Mesh cross-section is authored against the class default, not acceptance overrides."""
        return type(self).spec

    def simulated_profile_points(self):
        if self.dimensions is None:
            raise RuntimeError("Component dimensions are not applied")
        template = self.profile_template_spec()
        diameter, width, _ = template.extents_m
        radial = self.dimensions.diameter_m / diameter
        axial = self.dimensions.width_m / width
        x, y, z = self.spec.center_m
        return [
            (
                x + r * radial * math.cos(math.tau * i / SECTIONS),
                y + offset * axial,
                z + r * radial * math.sin(math.tau * i / SECTIONS),
            )
            for i in range(SECTIONS)
            for r, offset in self.profile
        ]

    async def apply(self, dimensions: Dimensions):
        if self.session is not None:
            diameter, width, _ = self.profile_template_spec().extents_m
            radial = dimensions.diameter_m / diameter
            axial = dimensions.width_m / width
            cx, cy, cz = self.spec.center_m
            code = f"""import bpy, math, json
if bpy.context.mode != "OBJECT":
    raise ValueError("Object Mode required")
scene = bpy.context.scene
required_scene = {self.scene_id!r}
if required_scene is not None and scene.session_uid != required_scene:
    raise ValueError("Active Blender scene changed")
sections = {SECTIONS}
profile = {self.profile!r}
name = {self.target!r}
owner = {self.owner!r}
expected = {self.identity!r}
{CREATE if self.identity is None else CHECK}
_units = getattr(scene, "unit_settings", None)
unit = 1.0 if _units is None or _units.system == "NONE" else _units.scale_length
obj.scale = ({radial!r}, {axial!r}, {radial!r})
obj.location = ({cx!r} / unit, {cy!r} / unit, {cz!r} / unit)
bpy.context.view_layer.update()
print("TYRE_APPLIED:" + json.dumps([scene.session_uid, obj.session_uid, obj.data.session_uid]))
"""
            result = await self.session.call_tool("execute_blender_code", arguments={"code": code})
            message = checked_text(result)
            marker = "TYRE_APPLIED:"
            if marker not in message:
                raise RuntimeError("Blender did not confirm the tyre operation")
            ids = json.loads(message.rsplit(marker, 1)[1])
            if (not isinstance(ids, list) or len(ids) != 3 or any(type(i) is not int for i in ids)
                    or self.identity is not None and tuple(ids) != self.identity):
                raise RuntimeError("Unexpected Blender identity")
            self.identity = tuple(ids)
        self.dimensions = dimensions

    async def measure(self):
        if self.session is not None:
            return await inspect_geometry(self.session, self.target, self.spec)
        points = self.simulated_profile_points()
        xs, ys, zs = zip(*points)
        return evaluate({
            "scene": "Simulation", "view_layer": "Simulation", "frame": 1,
            "unit_system": "METRIC", "unit_scale": 1, "empty_meshes": [],
            "meshes": [{
                "name": self.target,
                "vertices": len(points),
                "faces": len(points),
                "min": [min(xs), min(ys), min(zs)],
                "max": [max(xs), max(ys), max(zs)],
            }],
        }, self.target, self.spec)
